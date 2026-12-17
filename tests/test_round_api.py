import asyncio
import json
import logging
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

import httpx
import pyarrow.parquet as pq
from fastapi import FastAPI, HTTPException

from test_question_bank import fixture_rows, fixture_table
from trivia.question_bank import DiskQuestionBankProvider, validate_question_bank
from trivia.round_api import create_round_router
from trivia.rounds import RoundEngine

PREFIX = "/api/v1/rounds"
SETUP = {"displayName": "  Private Player  ", "difficulty": "easy"}


class SyntheticProvider:
    def __init__(self):
        self.bank = validate_question_bank(fixture_table(list(reversed(fixture_rows()))))
        self.loads = 0

    def load(self):
        self.loads += 1
        return self.bank


class RoundAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.provider = SyntheticProvider()
        self.now = 0
        self.offset = 0
        self.draws = []
        self.app, self.client = await self.make_client(self.provider)

    async def make_client(self, provider):
        def draw(upper):
            self.draws.append(upper)
            return self.offset

        app = FastAPI()
        app.include_router(create_round_router(provider, clock=lambda: self.now, draw_offset=draw))
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(client.aclose)
        return app, client

    def payload(self, response, status):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.json()

    def error(self, response, status, code):
        body = self.payload(response, status)
        self.assertEqual(set(body), {"code", "message"})
        self.assertEqual(body["code"], code)
        self.assertIsInstance(body["message"], str)
        self.assertTrue(body["message"])
        return body

    async def start(self, difficulty="easy", client=None):
        response = await (client or self.client).post(PREFIX, json=SETUP | {"difficulty": difficulty})
        body = self.payload(response, 201)
        self.assertEqual(set(body), {"roundId", "totalQuestions"})
        self.assertEqual(body["totalQuestions"], 5)
        self.assertRegex(body["roundId"], r"^[A-Za-z0-9_-]{43}$")
        return {"X-Round-ID": body["roundId"]}

    async def current(self, headers):
        return await self.client.get(f"{PREFIX}/current-question", headers=headers)

    async def result(self, headers):
        return await self.client.get(f"{PREFIX}/result", headers=headers)

    async def answer(self, headers, question_id, choice_id):
        return await self.client.put(
            f"{PREFIX}/answers/{question_id}", headers=headers, json={"choiceId": choice_id}
        )

    async def complete(self, headers, picks=("b",) * 5):
        for i, choice in enumerate(picks):
            question = self.payload(await self.current(headers), 200)
            receipt = self.payload(await self.answer(headers, question["questionId"], choice), 200)
            self.assertEqual(receipt, {
                "questionId": question["questionId"], "answeredCount": i + 1,
                "state": "complete" if i == 4 else "active",
            })

    async def test_all_offsets_at_every_difficulty_show_both_subjects_in_stored_order(self):
        rows = {row["question_id"]: row for row in fixture_rows()}
        seen_rounds = set()
        for difficulty in ("easy", "medium", "hard"):
            for start in range(25):
                with self.subTest(difficulty=difficulty, start=start):
                    self.offset = start
                    headers = await self.start(difficulty)
                    seen_rounds.add(headers["X-Round-ID"])
                    subjects = set()
                    for index in range(5):
                        question_id = f"{difficulty}.{(start + index) % 25}"
                        row = rows[question_id]
                        question = self.payload(await self.current(headers), 200)
                        self.assertEqual(question, {
                            "state": "active", "questionNumber": index + 1, "totalQuestions": 5,
                            "questionId": question_id, "prompt": row["prompt"],
                            "choices": [
                                {"choiceId": choice["choice_id"], "text": choice["text"]}
                                for choice in row["choices"]
                            ],
                        })
                        subjects.add(row["subject"])
                        self.payload(await self.answer(headers, question_id, "a"), 200)
                    self.assertEqual(subjects, {"laboratory_science", "computer_engineering"})
        self.assertEqual(self.draws, [25] * 75)
        self.assertEqual(self.provider.loads, 75)  # No provider calls on reads or answers.
        self.assertEqual(len(seen_rounds), 75)

    async def test_all_correct_wrong_and_mixed_scores_and_completed_receipts(self):
        for choices, expected in [(("b",) * 5, 5), (("a",) * 5, 0), (("a", "b", "c", "b", "d"), 2)]:
            with self.subTest(expected=expected):
                headers = await self.start()
                await self.complete(headers, choices)
                self.assertEqual(self.payload(await self.current(headers), 200), {"state": "complete"})
                for index in (0, 4):
                    qid = f"easy.{index}"
                    self.assertEqual(self.payload(await self.answer(headers, qid, choices[index]), 200), {
                        "questionId": qid, "answeredCount": index + 1,
                        "state": "complete" if index == 4 else "active",
                    })
                self.error(await self.answer(headers, "easy.4", "different"), 409, "ANSWER_ALREADY_ACCEPTED")
                self.error(await self.answer(headers, "easy.5", "b"), 409, "QUESTION_NOT_CURRENT")
                for _ in range(2):
                    self.assertEqual(
                        self.payload(await self.result(headers), 200),
                        {"correctCount": expected, "totalQuestions": 5},
                    )

    async def test_invalid_stale_and_read_requests_do_not_advance(self):
        headers = await self.start()
        first = self.payload(await self.current(headers), 200)
        self.error(await self.result(headers), 409, "ROUND_IN_PROGRESS")
        for qid, choice, status, code in [
            ("easy.1", "b", 409, "QUESTION_NOT_CURRENT"),
            ("not-in-bank", "b", 409, "QUESTION_NOT_CURRENT"),
            ("easy.0", "not-a-choice", 422, "INVALID_INPUT"),
        ]:
            self.error(await self.answer(headers, qid, choice), status, code)
            self.assertEqual(self.payload(await self.current(headers), 200), first)
        await self.complete(headers, ("a",) * 5)
        self.assertEqual(self.payload(await self.result(headers), 200)["correctCount"], 0)

    async def test_competing_answers_are_serialized(self):
        headers = await self.start()
        original_answer = RoundEngine.answer
        ready = Barrier(2)

        def answer_together(engine, *args):
            ready.wait(timeout=5)
            return original_answer(engine, *args)

        with patch.object(RoundEngine, "answer", answer_together):
            correct, wrong = await asyncio.gather(
                self.answer(headers, "easy.0", "b"), self.answer(headers, "easy.0", "a")
            )
        winner, loser = (correct, wrong) if correct.status_code == 200 else (wrong, correct)
        receipt = self.payload(winner, 200)
        self.error(loser, 409, "ANSWER_ALREADY_ACCEPTED")
        winner_choice = "b" if winner is correct else "a"
        self.assertEqual(self.payload(await self.answer(headers, "easy.0", winner_choice), 200), receipt)
        self.assertEqual(self.payload(await self.current(headers), 200)["questionNumber"], 2)
        for index in range(1, 5):
            self.payload(await self.answer(headers, f"easy.{index}", "a"), 200)
        self.assertEqual(self.payload(await self.result(headers), 200)["correctCount"], int(winner is correct))

    async def test_dropped_answer_response_is_recovered_by_retry_and_read(self):
        headers = await self.start()
        accepted = []

        async def drop_answer_response(scope, receive, send):
            async def drop(message):
                if message["type"] == "http.response.start":
                    accepted.append(message["status"])
                    raise httpx.ReadError("Synthetic lost response")
            await self.app(scope, receive, drop)

        path = f"{PREFIX}/answers/easy.0"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=drop_answer_response),
            base_url="http://test",
        ) as dropping_client:
            with self.assertRaises(httpx.ReadError):
                await dropping_client.put(path, headers=headers, json={"choiceId": "b"})
        self.assertEqual(accepted, [200])
        receipt = self.payload(await self.answer(headers, "easy.0", "b"), 200)
        self.assertEqual(receipt, {"questionId": "easy.0", "answeredCount": 1, "state": "active"})
        self.assertEqual(self.payload(await self.current(headers), 200)["questionId"], "easy.1")
        for index in range(1, 5):
            self.payload(await self.answer(headers, f"easy.{index}", "a"), 200)
        self.assertEqual(self.payload(await self.result(headers), 200)["correctCount"], 1)

    async def test_exact_expiry_only_moves_on_new_answers_including_final_answer(self):
        idle = await self.start()
        active = await self.start()
        self.now = 1799
        self.payload(await self.current(idle), 200)
        self.error(await self.answer(idle, "easy.0", "invalid"), 422, "INVALID_INPUT")
        self.payload(await self.answer(active, "easy.0", "b"), 200)
        self.now = 1800
        self.error(await self.current(idle), 404, "ROUND_UNAVAILABLE")
        self.error(await self.answer(idle, "easy.0", "b"), 404, "ROUND_UNAVAILABLE")
        self.error(await self.result(idle), 404, "ROUND_UNAVAILABLE")

        self.now = 3598
        self.payload(await self.answer(active, "easy.0", "b"), 200)
        self.error(await self.answer(active, "easy.0", "a"), 409, "ANSWER_ALREADY_ACCEPTED")
        self.error(await self.result(active), 409, "ROUND_IN_PROGRESS")
        near_expiry = await self.start()
        for index in range(4):
            self.payload(await self.answer(near_expiry, f"easy.{index}", "b"), 200)
        self.now = 3599
        self.error(await self.current(active), 404, "ROUND_UNAVAILABLE")
        self.now = 5397
        self.payload(await self.answer(near_expiry, "easy.4", "b"), 200)
        self.now = 7196
        self.payload(await self.answer(near_expiry, "easy.4", "b"), 200)
        self.payload(await self.result(near_expiry), 200)
        self.now = 7197
        self.error(await self.result(near_expiry), 404, "ROUND_UNAVAILABLE")
        self.error(await self.answer(near_expiry, "easy.4", "b"), 404, "ROUND_UNAVAILABLE")

    async def test_capacity_counts_completion_and_reclaims_expired_without_evicting(self):
        expiring = await self.start()
        self.now = 100
        completed = await self.start()
        await self.complete(completed)
        active = [await self.start() for _ in range(97)]
        # Both contenders pass the first capacity check before either can finish loading.
        original_load = self.provider.load
        ready = Barrier(2)

        def load_together():
            ready.wait(timeout=5)
            return original_load()

        with patch.object(self.provider, "load", load_together):
            requests = await asyncio.gather(*(self.client.post(PREFIX, json=SETUP) for _ in range(2)))
        self.assertCountEqual([response.status_code for response in requests], [201, 503])
        self.error(next(r for r in requests if r.status_code == 503), 503, "ROUND_CAPACITY_REACHED")
        self.payload(await self.current(expiring), 200)
        self.payload(await self.result(completed), 200)
        self.now = 1800
        await self.start()  # No read of the expired entry was needed to free the slot.
        self.error(await self.current(expiring), 404, "ROUND_UNAVAILABLE")
        self.error(await self.client.post(PREFIX, json=SETUP), 503, "ROUND_CAPACITY_REACHED")
        self.payload(await self.result(completed), 200)
        for headers in active:
            self.payload(await self.current(headers), 200)

    async def test_round_keeps_original_questions_and_keys(self):
        headers = await self.start()
        replacement = fixture_rows()
        for row in replacement:
            row["correct_choice_id"] = "a"
            row["prompt"] = "Replacement prompt"
        self.provider.bank = validate_question_bank(fixture_table(replacement))
        new_headers = await self.start()
        self.assertEqual(self.payload(await self.current(headers), 200)["prompt"], "Synthetic question?")
        self.assertEqual(self.payload(await self.current(new_headers), 200)["prompt"], "Replacement prompt")
        await self.complete(headers)
        await self.complete(new_headers)
        self.assertEqual(self.payload(await self.result(headers), 200)["correctCount"], 5)
        self.assertEqual(self.payload(await self.result(new_headers), 200)["correctCount"], 0)

    async def test_validation_and_header_errors_are_safe_and_router_local(self):
        @self.app.get("/sibling")
        def sibling(required: int):
            return required

        for payload in [
            {}, None, [], {"displayName": 123, "difficulty": "easy"},
            SETUP | {"displayName": " \t "}, SETUP | {"displayName": "x" * 41},
            SETUP | {"difficulty": "Private Player"}, SETUP | {"difficulty": "Easy"},
            SETUP | {"extra": "Private Player"},
        ]:
            self.error(await self.client.post(PREFIX, json=payload), 422, "INVALID_INPUT")
        for content in [b'{"displayName":"Private Player",', b'{"displayName":"\xff"}']:
            response = await self.client.post(PREFIX, content=content, headers={"Content-Type": "application/json"})
            self.error(response, 422, "INVALID_INPUT")
            self.assertNotIn("Private Player", response.text)
        self.assertEqual(self.provider.loads, 0)
        self.payload(await self.client.post(PREFIX, json=SETUP | {"displayName": " " + "x" * 40 + " "}), 201)
        headers = await self.start()
        for path, method, kwargs in [
            ("/current-question", "GET", {}), ("/result", "GET", {}),
            ("/answers/easy.0", "PUT", {"json": {"choiceId": "b"}}),
        ]:
            for bad_headers in [{}, {"X-Round-ID": "bad-id"}, list(headers.items()) * 2]:
                response = await self.client.request(method, PREFIX + path, headers=bad_headers, **kwargs)
                self.error(response, 422, "INVALID_INPUT")
            unknown = {"X-Round-ID": "Z" * 43}
            response = await self.client.request(method, PREFIX + path, headers=unknown, **kwargs)
            self.error(response, 404, "ROUND_UNAVAILABLE")
        for payload in [{}, {"choiceId": 2}, {"choiceId": "b", "extra": "Private Player"}]:
            response = await self.client.put(f"{PREFIX}/answers/easy.0", headers=headers, json=payload)
            self.error(response, 422, "INVALID_INPUT")
        self.assertEqual(self.payload(await self.current(headers), 200)["questionNumber"], 1)
        self.assertNotIn("Cache-Control", (await self.client.get("/sibling")).headers)
        self.assertIn("detail", (await self.client.get("/sibling")).json())

    async def test_decoder_value_error_is_safe_and_does_not_change_round_state(self):
        @self.app.post("/sibling")
        def sibling(payload: dict):
            return payload

        with patch("starlette.requests.json", wraps=json) as decoder:
            decoder.loads.side_effect = ValueError("Synthetic decoder detail")
            response = await self.client.post(PREFIX, json=SETUP)
            self.error(response, 422, "INVALID_INPUT")
            self.assertNotIn("Synthetic decoder detail", response.text)
            self.assertNotIn(SETUP["displayName"].strip(), response.text)
            sibling_response = await self.client.post("/sibling", json=SETUP)
            self.assertEqual(sibling_response.status_code, 400)
            self.assertNotIn("Cache-Control", sibling_response.headers)
        self.assertEqual(self.provider.loads, 0)
        self.assertEqual(self.draws, [])

        headers = await self.start()
        before = self.payload(await self.current(headers), 200)
        with patch("starlette.requests.json", wraps=json) as decoder:
            decoder.loads.side_effect = ValueError("Synthetic decoder detail")
            response = await self.answer(headers, before["questionId"], "b")
            self.error(response, 422, "INVALID_INPUT")
            self.assertNotIn("Synthetic decoder detail", response.text)
        self.assertEqual(self.payload(await self.current(headers), 200), before)
        await self.complete(headers, ("a",) * 5)
        self.assertEqual(self.payload(await self.result(headers), 200)["correctCount"], 0)

    async def test_unrelated_http_error_with_value_error_cause_is_unchanged(self):
        headers = await self.start()

        def unrelated_failure(*args):
            raise HTTPException(status_code=400, detail="Unrelated error") from ValueError()

        with patch.object(RoundEngine, "current", unrelated_failure):
            response = await self.current(headers)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "Unrelated error"})

    async def test_disk_unavailable_is_safe_and_retry_can_load_synthetic_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "private-bank-path.parquet"
            _, client = await self.make_client(DiskQuestionBankProvider(path))
            response = await client.post(PREFIX, json=SETUP)
            self.error(response, 503, "BANK_UNAVAILABLE")
            self.assertNotIn("private-bank-path", response.text)
            self.assertEqual(self.draws, [])
            pq.write_table(fixture_table(), path)
            headers = await self.start(client=client)
            self.payload(await client.get(f"{PREFIX}/current-question", headers=headers), 200)

    async def test_request_logs_do_not_contain_player_data(self):
        rows = fixture_rows()
        rows[0]["choices"][1]["choice_id"] = "private-accepted-answer"
        rows[0]["correct_choice_id"] = "private-accepted-answer"
        self.provider.bank = validate_question_bank(fixture_table(rows))
        records = []
        original_handle = logging.Logger.handle

        def capture(logger, record):
            records.append(record.getMessage())
            original_handle(logger, record)

        with self.assertLogs("httpx", level="INFO"), patch.object(logging.Logger, "handle", capture):
            headers = await self.start()
            self.payload(await self.current(headers), 200)
            self.error(await self.answer(headers, "easy.0", "private-rejected-answer"), 422, "INVALID_INPUT")
            self.payload(await self.answer(headers, "easy.0", "private-accepted-answer"), 200)
            self.error(await self.client.post(PREFIX, json=SETUP | {"difficulty": "Private Player"}), 422, "INVALID_INPUT")
        self.assertTrue(records)
        for secret in (
            "Private Player", "private-rejected-answer", "private-accepted-answer",
            headers["X-Round-ID"], "choiceId",
        ):
            self.assertNotIn(secret, "\n".join(records))
