"""Opt-in real Chromium tests. Requires the owner-reviewed local bank."""

import http.client
import io
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from unittest.mock import Mock

from playwright.sync_api import Error as BrowserError, expect, sync_playwright


ROOT = Path(__file__).resolve().parents[2]
BANK = ROOT / "data" / "questions.parquet"
ROUNDS = "/api/v1/rounds"
LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8000


def available_port(port=0):
    with socket.socket() as sock:
        sock.bind((LOOPBACK, port))
        return sock.getsockname()[1]


def serve_override(*args, cwd=ROOT):
    port = available_port()
    return serve("--port", str(port), *args, port=port, cwd=cwd)


@contextmanager
def serve(*args, port=DEFAULT_PORT, cwd=ROOT):
    available_port(port)
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    # Never inherit a default credential-file setting in the local child.
    env.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
    with subprocess.Popen(
        [sys.executable, "-m", "trivia", *args],
        cwd=cwd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("The local launcher exited before readiness.")
                connection = http.client.HTTPConnection(LOOPBACK, port, timeout=1)
                try:
                    connection.request("GET", "/")
                    response = connection.getresponse()
                    if response.status == 200 and b"<title>Lab &amp; Logic</title>" in response.read():
                        break
                except OSError:
                    time.sleep(0.1)
                finally:
                    connection.close()
            else:
                raise RuntimeError("The local GUI did not become ready.")
            if process.poll() is not None:
                raise RuntimeError("The local launcher exited during readiness.")
            yield f"http://{LOOPBACK}:{port}"
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class LocalBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BANK.is_file():
            raise RuntimeError("Install the authorized seed bank before running the browser suite.")
        playwright = cls.enterClassContext(sync_playwright())
        cls.browser = playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    @contextmanager
    def isolated_page(self, **options):
        context = self.browser.new_context(accept_downloads=False, **options)
        try:
            page = context.new_page()
            page.set_default_timeout(8_000)
            yield page
        except BrowserError:
            # Browser diagnostics can include API URLs, DOM text and submitted values.
            raise self.failureException(
                "A Chromium operation failed (details omitted to protect test data)."
            ) from None
        finally:
            context.close()

    def start_round(self, page, difficulty):
        self.assertTrue(page.locator("#setup").is_visible())
        self.assertFalse(page.locator("#display-name").input_value())
        self.assertFalse(page.locator("#difficulty").input_value())
        page.locator("#display-name").fill("Browser test")
        page.locator("#difficulty").select_option(difficulty)
        page.locator("#start").click()

    def question(self, page, number):
        page.get_by_role("heading", name=f"Question {number} of 5", exact=True).wait_for()

    def answer(self, page):
        page.get_by_role("radio").first.check()
        page.locator("#submit-answer").click()

    def assert_no_storage(self, page):
        self.assertTrue(page.evaluate("""async () =>
            localStorage.length === 0 && sessionStorage.length === 0 &&
            (await indexedDB.databases()).length === 0 &&
            (await caches.keys()).length === 0 &&
            (await navigator.serviceWorker.getRegistrations()).length === 0
        """), "Unexpected browser storage")
        self.assertFalse(bool(page.context.cookies()), "Unexpected cookies")

    def assert_round_payloads(self, responses):
        round_ids = set()
        for response in responses:
            self.assertEqual(response.headers.get("cache-control"), "no-store")
            payload = response.json()
            path = response.url.split(ROUNDS, 1)[1]
            if path == "":
                self.assertEqual(response.status, 201)
                self.assertTrue(set(payload) == {"roundId", "totalQuestions"})
                self.assertTrue(payload["roundId"] not in round_ids, "Replay reused a round")
                round_ids.add(payload["roundId"])
            elif path == "/current-question" and payload.get("state") == "active":
                self.assertTrue(set(payload) == {
                    "state", "questionNumber", "totalQuestions", "questionId", "prompt", "choices"
                })
                self.assertTrue(all(set(choice) == {"choiceId", "text"} for choice in payload["choices"]))
            elif path == "/current-question":
                self.assertTrue(payload == {"state": "complete"})
            elif path.startswith("/answers/"):
                self.assertTrue(set(payload) == {"questionId", "answeredCount", "state"})
            elif path == "/result":
                self.assertTrue(set(payload) == {"correctCount", "totalQuestions"})
            else:
                self.fail("Unexpected round API response")
        self.assertEqual(len(round_ids), 2)

    def test_setup_errors_are_discoverable_and_clear_independently_with_keyboard(self):
        with serve_override() as url:
            for width in (1280, 320):
                with self.subTest(width=width), self.isolated_page() as page:
                    page.set_viewport_size({"width": width, "height": 720})
                    page.goto(url)
                    name = page.get_by_role("textbox", name=re.compile("^Display name"))
                    difficulty = page.get_by_role("combobox", name="Difficulty")
                    start = page.get_by_role("button", name="Start round")
                    name_error = page.locator("#display-name-error")
                    difficulty_error = page.locator("#difficulty-error")
                    status = page.get_by_role("status")

                    expect(name_error).to_be_hidden()
                    expect(difficulty_error).to_be_hidden()
                    for field in (name, difficulty, start):
                        page.keyboard.press("Tab")
                        expect(field).to_be_focused()
                    page.keyboard.press("Enter")

                    expect(name).to_be_focused()
                    self.assert_focus_ring(name)
                    expect(status).to_be_empty()
                    expect(name_error).to_be_in_viewport()
                    expect(difficulty_error).to_be_in_viewport()
                    expect(name).to_have_accessible_description("Enter a display name.")
                    expect(difficulty).to_have_accessible_description("Choose a difficulty.")
                    expect(name).to_have_attribute("aria-invalid", "true")
                    expect(difficulty).to_have_attribute("aria-invalid", "true")
                    self.assertTrue(page.evaluate(
                        "document.documentElement.scrollWidth === window.innerWidth"
                    ), "Setup errors caused horizontal overflow")

                    # Reload so Enter from the blank name is the first submit.
                    page.reload()
                    page.keyboard.press("Tab")
                    expect(name).to_be_focused()
                    page.keyboard.press("Enter")
                    expect(name).to_be_focused()
                    expect(status).to_have_text("Enter a display name. Choose a difficulty.")
                    expect(name).to_have_accessible_description("Enter a display name.")
                    expect(difficulty).to_have_accessible_description("Choose a difficulty.")

                    page.keyboard.type("Browser test")
                    expect(name_error).to_be_hidden()
                    expect(status).to_be_empty()
                    self.assertIsNone(name.get_attribute("aria-describedby"))
                    self.assertIsNone(name.get_attribute("aria-invalid"))
                    expect(difficulty_error).to_be_visible()
                    page.keyboard.press("Tab")
                    expect(difficulty).to_be_focused()
                    expect(difficulty).to_have_accessible_description("Choose a difficulty.")
                    page.keyboard.press("ArrowDown")
                    expect(difficulty).to_have_value("easy")
                    expect(difficulty_error).to_be_hidden()
                    self.assertIsNone(difficulty.get_attribute("aria-describedby"))
                    self.assertIsNone(difficulty.get_attribute("aria-invalid"))
                    page.keyboard.press("Tab")
                    expect(start).to_be_focused()
                    page.keyboard.press("Enter")
                    self.question(page, 1)

    def assert_focus_ring(self, locator):
        expect(locator).to_have_css("outline-style", "solid")
        expect(locator).to_have_css("outline-width", "3px")
        expect(locator).to_have_css("outline-offset", "3px")

    def assert_notebook_layout(self, page, *, narrow, targets):
        self.assertTrue(page.evaluate(
            "document.documentElement.scrollWidth === window.innerWidth"
        ), "Notebook caused horizontal overflow")
        panel = page.locator(".play-panel").bounding_box()
        plate = page.locator(".plate").bounding_box()
        self.assertTrue(page.locator(".plate-art").is_visible())
        if narrow:
            self.assertAlmostEqual(plate["x"], panel["x"], delta=1)
            self.assertAlmostEqual(plate["y"], panel["y"] + panel["height"], delta=1)
            self.assertLessEqual(plate["height"], 96)
        else:
            self.assertAlmostEqual(plate["y"], panel["y"], delta=1)
            self.assertAlmostEqual(plate["x"], panel["x"] + panel["width"], delta=1)
        for target in targets:
            box = target.bounding_box()
            self.assertGreaterEqual(min(box["width"], box["height"]), 48)

    def test_field_notebook_keyboard_round_and_replay_at_narrow_and_desktop_widths(self):
        with serve_override() as url:
            for width in (320, 1200):
                with self.subTest(width=width), self.isolated_page(
                    viewport={"width": width, "height": 768},
                ) as page:
                    page.goto(url)
                    name = page.locator("#display-name")
                    difficulty = page.locator("#difficulty")
                    start = page.locator("#start")
                    submit = page.locator("#submit-answer")
                    replay = page.locator("#replay")
                    narrow = width == 320
                    self.assert_notebook_layout(page, narrow=narrow, targets=(name, difficulty, start))
                    page.keyboard.press("Tab")
                    for player in ("Sample Player", "W" * 40):
                        expect(name).to_be_focused()
                        page.keyboard.type(player)
                        page.keyboard.press("Tab")
                        expect(difficulty).to_be_focused()
                        page.keyboard.press("ArrowDown")
                        page.keyboard.press("Tab")
                        expect(start).to_be_focused()
                        page.keyboard.press("Enter")
                        for number in range(1, 6):
                            self.question(page, number)
                            heading = page.locator("#progress")
                            expect(heading).to_be_focused()
                            self.assert_focus_ring(heading)
                            expect(page.locator("#progress-segments .reached")).to_have_count(number)
                            radios = page.get_by_role("radio")
                            rows = page.locator("#choices label")
                            self.assert_notebook_layout(page, narrow=narrow, targets=(*rows.all(), submit))
                            expect(submit).to_be_disabled()
                            page.keyboard.press("Tab")
                            expect(radios.first).to_be_focused()
                            page.keyboard.press("ArrowRight")
                            expect(radios.nth(1)).to_be_focused()
                            expect(radios.nth(1)).to_be_checked()
                            self.assert_focus_ring(rows.nth(1))
                            page.keyboard.press("Tab")
                            expect(submit).to_be_focused()
                            page.keyboard.press("Enter")
                        score = page.get_by_role("heading", name="Round complete")
                        expect(score).to_be_focused()
                        expect(score).to_have_accessible_description(re.compile(
                            r"^[0-5] out of 5 questions correct\.$"
                        ))
                        self.assert_notebook_layout(page, narrow=narrow, targets=(replay,))
                        page.keyboard.press("Tab")
                        expect(replay).to_be_focused()
                        self.assert_focus_ring(replay)
                        page.keyboard.press("Enter")
                        expect(name).to_be_focused()
                        expect(name).to_have_value("")
                        expect(difficulty).to_have_value("")

    def test_field_notebook_phone_answer_label_is_a_touch_target(self):
        with serve_override() as url, self.isolated_page(
            viewport={"width": 390, "height": 780}, is_mobile=True, has_touch=True,
        ) as page:
            page.goto(url)
            page.locator("#display-name").fill("Sample Player")
            page.locator("#difficulty").select_option("easy")
            page.locator("#start").tap()
            self.question(page, 1)
            row = page.locator("#choices label").first
            width = row.bounding_box()["width"]
            row.tap(position={"x": width - 10, "y": 24})  # Away from the native radio.
            expect(page.get_by_role("radio").first).to_be_checked()
            page.locator("#submit-answer").tap()
            self.question(page, 2)

    def test_default_play_and_replay_at_each_difficulty(self):
        with serve() as url:
            for difficulty in ("easy", "medium", "hard"):
                with self.subTest(difficulty=difficulty), self.isolated_page() as page:
                    responses = []
                    page.on("response", lambda r: responses.append(r) if r.url.startswith(url + ROUNDS) else None)
                    page.goto(url)
                    for _ in range(2):
                        self.start_round(page, difficulty)
                        for number in range(1, 6):
                            self.question(page, number)
                            self.assert_no_storage(page)
                            self.answer(page)
                        expect(page.get_by_role("heading", name="Round complete")).to_have_accessible_description(
                            re.compile(r"^[0-5] out of 5 questions correct\.$")
                        )
                        self.assert_no_storage(page)
                        page.locator("#replay").click()
                        self.assert_no_storage(page)
                    self.assert_round_payloads(responses)

    def test_dropped_answer_response_retries_same_accepted_answer(self):
        with serve_override() as url, self.isolated_page() as page:
            attempts = []

            def drop_first(route):
                upstream = route.fetch()
                attempts.append((
                    route.request.url, route.request.header_value("x-round-id"),
                    route.request.post_data_json, upstream.status, upstream.json(),
                ))
                if len(attempts) == 1:
                    route.abort()
                else:
                    route.fulfill(response=upstream)

            page.route(f"{url}{ROUNDS}/answers/*", drop_first)
            page.goto(url)
            self.start_round(page, "easy")
            self.question(page, 1)
            self.answer(page)
            page.get_by_text("The answer could not be confirmed. Retry the same answer.", exact=True).wait_for()
            self.question(page, 1)
            page.locator("#retry").click()
            self.question(page, 2)
            self.assertEqual(len(attempts), 2)
            self.assertTrue(attempts[0] == attempts[1], "Retry did not match the original request and receipt")
            self.assertTrue(attempts[0][3] == 200 and attempts[0][4].get("answeredCount") == 1)
            self.assert_no_storage(page)

    def test_lost_round_after_restart_returns_to_setup(self):
        with self.isolated_page() as page:
            with serve_override() as url:
                page.goto(url)
                self.start_round(page, "medium")
                self.question(page, 1)
            # Keep the page and its round ID. Reach the fresh process through
            # the original browser URL without depending on OS port reuse.
            with tempfile.TemporaryDirectory() as elsewhere, serve_override(cwd=elsewhere) as replacement:
                def forward(route):
                    target = replacement + route.request.url.removeprefix(url)
                    route.fulfill(response=route.fetch(url=target))

                page.route(f"{url}{ROUNDS}**", forward)
                with page.expect_response(lambda r: r.request.method == "PUT") as received:
                    self.answer(page)
                self.assertEqual(received.value.status, 404)
                self.assertTrue(received.value.json().get("code") == "ROUND_UNAVAILABLE")
                page.get_by_text(re.compile("^This round has expired or is no longer available")).wait_for()
                self.assertFalse(page.locator("#retry").is_visible())
                page.locator("#restart").click()
                self.start_round(page, "medium")
                self.question(page, 1)
                self.assert_no_storage(page)

    def test_bank_override_and_gui_only_files(self):
        with tempfile.TemporaryDirectory() as elsewhere, self.isolated_page() as page:
            # A missing override must not silently fall back to the valid default.
            with serve_override("--bank-path", "missing.parquet", cwd=elsewhere) as url:
                page.goto(url)
                self.start_round(page, "hard")
                page.get_by_text(re.compile("^The question bank is temporarily unavailable")).wait_for()
            with serve_override("--bank-path", str(BANK), cwd=elsewhere) as url:
                page.goto(url)
                for path, mime in (("/", "text/html"), ("/styles.css", "text/css"), ("/round.mjs", "text/javascript")):
                    response = page.request.get(url + path)
                    self.assertEqual(response.status, 200)
                    self.assertTrue(response.headers["content-type"].startswith(mime))
                for path in ("/data/questions.parquet", "/questions.parquet",
                             "/docs/local-seed-bank.md", "/trivia/question_bank.py",
                             "/browser/index.html", "/openapi.json"):
                    response = page.request.get(url + path)
                    self.assertEqual(response.status, 404)
                self.start_round(page, "hard")
                self.question(page, 1)


class BrowserFailureRedactionTests(unittest.TestCase):
    def test_unittest_redaction_omits_raw_playwright_diagnostics(self):
        harness = LocalBrowserTests("test_default_play_and_replay_at_each_difficulty")
        harness.browser = Mock()
        diagnostic = "synthetic Playwright diagnostic sentinel"

        def forced_failure():
            with harness.isolated_page():
                raise BrowserError(diagnostic)

        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream).run(unittest.FunctionTestCase(forced_failure))
        output = stream.getvalue()
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(len(result.errors), 0)
        self.assertIn("A Chromium operation failed (details omitted to protect test data).", output)
        self.assertFalse(diagnostic in output, "unittest printed the underlying browser diagnostic")
