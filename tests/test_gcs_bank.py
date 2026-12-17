import os
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, call, patch

import httpx
import pyarrow.parquet as pq
from google.api_core import exceptions as api_errors
from google.auth.exceptions import DefaultCredentialsError
from google.cloud.storage.exceptions import DataCorruption
from requests.exceptions import ReadTimeout

from test_question_bank import fixture_rows, fixture_table
from trivia import cloud, gcs_bank
from trivia.__main__ import create_app as create_local_app
from trivia.question_bank import BankUnavailableError

BUCKET = "synthetic-bank"
OBJECT = "approved/questions.parquet"
GENERATION = 123456789
CONFIG = {
    "TRIVIA_BANK_BUCKET": BUCKET,
    "TRIVIA_BANK_OBJECT": OBJECT,
    "TRIVIA_BANK_GENERATION": str(GENERATION),
}
PREFIX = "/api/v1/rounds"


def parquet_bytes(rows=None):
    with BytesIO() as output:
        pq.write_table(fixture_table(rows), output)
        return output.getvalue()


class BankTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(gcs_bank, "_loads", {}))
        self.now = 0
        self.client = Mock()
        self.factory = Mock(return_value=self.client)
        self.bucket = self.client.bucket.return_value
        self.blob = self.bucket.blob.return_value
        self.blob.download_as_bytes.return_value = parquet_bytes()

    def provider(self, generation=GENERATION):
        return gcs_bank.GCSQuestionBankProvider(
            BUCKET, OBJECT, generation, client_factory=self.factory, clock=lambda: self.now,
        )

    def assert_pin_reads(self, generations):
        self.assertEqual(self.factory.call_args_list, [call()] * len(generations))
        self.assertEqual(self.client.mock_calls, [
            operation
            for generation in generations
            for operation in (
                call.bucket(BUCKET),
                call.bucket().blob(OBJECT, generation=generation),
                call.bucket().blob().download_as_bytes(
                    if_generation_match=generation, retry=None, timeout=10.0,
                ),
            )
        ])

    def test_concurrent_first_use_and_process_cache(self):
        entered, waiting, release = Event(), Event(), Event()
        payload = parquet_bytes()

        def download(**kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Download was not released")
            return payload

        class ObservedFuture(Future):
            def result(self):
                waiting.set()
                return super().result(timeout=5)

        self.blob.download_as_bytes.side_effect = download
        with patch.object(gcs_bank, "Future", ObservedFuture), ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.provider().load)
            try:
                self.assertTrue(entered.wait(5))
                second = pool.submit(self.provider().load)
                self.assertTrue(waiting.wait(5))
                self.assertFalse(second.done())
                self.assert_pin_reads([GENERATION])
            finally:
                release.set()
            bank = first.result(timeout=5)
            self.assertIs(bank, second.result(timeout=5))

        self.assertEqual(len(bank["easy"]), 25)
        self.assertIs(self.provider().load(), bank)
        self.assert_pin_reads([GENERATION])

    def test_unavailable_categories_and_no_fallback_to_cached_other_pin(self):
        other_bank = self.provider(GENERATION - 1).load()
        rows = fixture_rows()
        rows[0]["correct_choice_id"] = "not-a-choice"
        failures = [
            (api_errors.NotFound("synthetic private detail"), "missing"),
            (api_errors.PreconditionFailed("synthetic private detail"), "generation_mismatch"),
            (api_errors.Forbidden("synthetic private detail"), "access"),
            (ReadTimeout("synthetic private detail"), "unreadable"),
            (DataCorruption(None, "synthetic private detail"), "invalid_data"),
            (b"not parquet", "invalid_data"),
            (parquet_bytes(rows), "invalid_data"),
        ]
        now = 0
        for index, (failure, category) in enumerate(failures):
            with self.subTest(category=category):
                self.now = now
                self.blob.download_as_bytes.side_effect = [failure]
                with self.assertLogs("trivia.gcs_bank", "WARNING") as logs:
                    with self.assertRaises(BankUnavailableError) as error:
                        self.provider().load()
                self.assertIsNone(error.exception.__context__)
                self.assertEqual(
                    logs.output, [f"WARNING:trivia.gcs_bank:Question bank load failed: {category}"],
                )
                self.assertIs(self.provider(GENERATION - 1).load(), other_bank)
                now += min(2**index, 8)
                self.now = now - 0.01
                with self.assertNoLogs("trivia.gcs_bank", "WARNING"):
                    with ThreadPoolExecutor(8) as pool:
                        def blocked(_):
                            with self.assertRaises(BankUnavailableError):
                                self.provider().load()

                        list(pool.map(blocked, range(16)))
                self.assert_pin_reads([GENERATION - 1] + [GENERATION] * (index + 1))

        self.now = now
        self.blob.download_as_bytes.side_effect = None
        bank = self.provider().load()
        self.assertIsNot(bank, other_bank)
        self.assertIs(bank, self.provider().load())
        self.assert_pin_reads([GENERATION - 1] + [GENERATION] * (len(failures) + 1))

    def test_adc_failure_is_safe_and_a_later_attempt_can_recover(self):
        self.factory.side_effect = [DefaultCredentialsError("synthetic private detail"), self.client]
        provider = self.provider()
        with self.assertLogs("trivia.gcs_bank", "WARNING") as logs:
            with self.assertRaises(BankUnavailableError):
                provider.load()
        self.assertEqual(logs.output, ["WARNING:trivia.gcs_bank:Question bank load failed: access"])
        self.client.bucket.assert_not_called()
        self.now = 1
        self.assertEqual(len(provider.load()["easy"]), 25)
        self.assertEqual(self.factory.call_args_list, [call(), call()])

    def test_cloud_factory_has_no_default_or_unpinned_mode(self):
        invalid_configs = [{}, CONFIG | {"TRIVIA_BANK_GENERATION": "latest"},
                           CONFIG | {"TRIVIA_BANK_GENERATION": "0"},
                           CONFIG | {"TRIVIA_BANK_OBJECT": ""}]
        with patch.object(gcs_bank.storage, "Client", self.factory):
            for config in invalid_configs:
                with self.subTest(config=config), patch.dict(os.environ, config, clear=True):
                    with self.assertRaisesRegex(ValueError, "positive TRIVIA_BANK_GENERATION"):
                        cloud.create_app()
        self.factory.assert_not_called()

    async def test_cloud_api_contract_and_no_local_fallback(self):
        self.enterContext(patch.dict(os.environ, CONFIG))
        self.enterContext(patch.object(gcs_bank.storage, "Client", self.factory))
        unavailable = await self.api_client(cloud.create_app())
        self.assertEqual((await unavailable.get("/")).status_code, 404)
        self.factory.assert_not_called()
        self.blob.download_as_bytes.side_effect = api_errors.NotFound("synthetic private detail")
        setup = {"difficulty": "easy", "displayName": "Synthetic player"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.parquet"
            path.write_bytes(parquet_bytes())
            local = await self.api_client(create_local_app(path))
            with self.assertLogs("trivia.gcs_bank", "WARNING"):
                response = await unavailable.post(PREFIX, json=setup)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.json(), {
                "code": "BANK_UNAVAILABLE",
                "message": "The question bank is temporarily unavailable.",
            })
            await self.play_round(local, setup)
        self.assert_pin_reads([GENERATION])

    async def test_cloud_round_uses_validated_pin(self):
        with patch.dict(os.environ, CONFIG), patch.object(gcs_bank.storage, "Client", self.factory):
            web = await self.api_client(cloud.create_app())
            await self.play_round(web, {"difficulty": "easy", "displayName": "Synthetic player"})
            await self.play_round(web, {"difficulty": "hard", "displayName": "Synthetic player"})
        self.assert_pin_reads([GENERATION])

    async def api_client(self, app):
        return await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ))

    async def play_round(self, web, setup):
        started = await web.post(PREFIX, json=setup)
        self.assertEqual(started.status_code, 201)
        headers = {"X-Round-ID": started.json()["roundId"]}
        for _ in range(5):
            question = await web.get(f"{PREFIX}/current-question", headers=headers)
            self.assertEqual(question.status_code, 200)
            body = question.json()
            self.assertEqual(set(body), {
                "state", "questionNumber", "totalQuestions", "questionId", "prompt", "choices",
            })
            receipt = await web.put(
                f"{PREFIX}/answers/{body['questionId']}", headers=headers, json={"choiceId": "b"},
            )
            self.assertEqual(receipt.status_code, 200)
        result = await web.get(f"{PREFIX}/result", headers=headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"correctCount": 5, "totalQuestions": 5})
