"""Loopback-only relay checks; all request and response data are synthetic."""

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import httpx

from trivia import local_relay
from trivia.__main__ import _gui_app

ROUNDS = "/api/v1/rounds"
ORIGIN = "http://127.0.0.1:8000"
ROUND_ID = "r" * 43
PLAYER = "Synthetic Player"
CHOICE = "synthetic-choice"
CREDENTIAL = "synthetic-credential"
SETUP = {"displayName": PLAYER, "difficulty": "easy"}
REQUEST_ROUND = {"X-Round-ID": ROUND_ID}


class StandIn(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls.append((self.command, self.path, dict(self.headers.items()), body))
        status, payload = self.server.reply
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Set-Cookie", f"unsafe={CREDENTIAL}")
        self.send_header("Authorization", CREDENTIAL)
        self.send_header("Location", "http://127.0.0.1:1/")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    do_POST = do_GET = do_PUT = reply


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.server = server
        server.calls = []
        server.reply = (201, {"roundId": ROUND_ID, "totalQuestions": 5})
        self.enterContext(patch.object(local_relay, "PROXY_PORT", server.server_port))
        app = _gui_app(redirect_slashes=False)
        local_relay.install_relay(app, 8000)
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN)
        )

    async def test_round_methods_and_headers_to_fixed_loopback(self):
        steps = [
            ("POST", ROUNDS, SETUP, 201, {"roundId": ROUND_ID, "totalQuestions": 5}),
            ("GET", f"{ROUNDS}/current-question", None, 200, {
                "state": "active", "questionNumber": 1, "totalQuestions": 5,
                "questionId": "easy.0", "prompt": "Synthetic prompt",
                "choices": [{"choiceId": CHOICE, "text": "Synthetic choice"}],
            }),
            ("PUT", f"{ROUNDS}/answers/easy.0", {"choiceId": CHOICE}, 200, {
                "questionId": "easy.0", "answeredCount": 1, "state": "active",
            }),
            ("GET", f"{ROUNDS}/result", None, 200, {"correctCount": 1, "totalQuestions": 5}),
        ]
        for method, path, body, status, payload in steps:
            with self.subTest(method=method, path=path):
                self.server.reply = (status, payload)
                headers = REQUEST_ROUND | {"Sec-Fetch-Site": "same-origin"}
                if method != "GET":
                    headers["Origin"] = ORIGIN
                headers.update(Authorization=CREDENTIAL, Cookie=f"local={CREDENTIAL}")
                headers["X-Forwarded-Host"] = "not-the-upstream.invalid"
                kwargs = {"json": body} if body else {}
                response = await self.client.request(method, path, headers=headers, **kwargs)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), payload)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                for name in ("Authorization", "Set-Cookie", "Location", "Access-Control-Allow-Origin"):
                    self.assertNotIn(name, response.headers)
                self.assertNotIn(CREDENTIAL, response.text)
                sent_method, sent_path, sent_headers, sent_body = self.server.calls[-1]
                self.assertEqual((sent_method, sent_path), (method, path))
                allowed = {"Host", "Accept", "Accept-Encoding"}
                if method != "POST":
                    allowed.add("X-Round-ID")
                    self.assertEqual(sent_headers["X-Round-ID"], ROUND_ID)
                if body:
                    allowed.update({"Content-Type", "Content-Length"})
                self.assertEqual(set(sent_headers), allowed)
                self.assertEqual(sent_headers["Host"], f"127.0.0.1:{self.server.server_port}")
                self.assertEqual(json.loads(sent_body) if sent_body else None, body)
        self.assertEqual(len(self.server.calls), 4)

    async def test_scope_and_browser_boundary_rejections_never_reach_upstream(self):
        for method, path, headers, status in [
            ("GET", "/", {"Host": "example.invalid"}, 403),
            ("POST", ROUNDS, {"Host": "localhost:8000", "Origin": ORIGIN}, 403),
            ("POST", ROUNDS, {"Origin": "http://127.0.0.1:8080"}, 403),
            ("POST", ROUNDS, {"Origin": "null"}, 403),
            ("POST", ROUNDS, {}, 403),
            ("GET", f"{ROUNDS}/result", REQUEST_ROUND | {"Origin": "https://example.invalid"}, 403),
            ("GET", f"{ROUNDS}/result", REQUEST_ROUND | {"Sec-Fetch-Site": "cross-site"}, 403),
            ("GET", "/api/v1/other", {}, 404),
            ("GET", "/api/v1/rounds-other", {}, 404),
            ("GET", f"{ROUNDS}/", {}, 404),
            ("GET", f"{ROUNDS}/result?filter=other", REQUEST_ROUND, 422),
            ("GET", f"{ROUNDS}/result", {}, 422),
            ("DELETE", ROUNDS, {"Origin": ORIGIN}, 405),
            ("OPTIONS", ROUNDS, {"Origin": ORIGIN, "Access-Control-Request-Method": "POST"}, 405),
        ]:
            with self.subTest(method=method, path=path, headers=headers):
                response = await self.client.request(method, path, headers=headers, json=SETUP)
                self.assertEqual(response.status_code, status)
                self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        response = await self.client.post(ROUNDS, headers={"Origin": ORIGIN}, content=b"text")
        self.assertEqual(response.status_code, 422)
        response = await self.client.post(ROUNDS, headers={"Origin": ORIGIN}, json={"large": "a" * 16384})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.server.calls, [])

    async def test_proxy_errors_and_non_game_responses_are_sanitized(self):
        for status, payload, expected, code in [
            (403, {"message": CREDENTIAL}, 403, "RELAY_ACCESS_DENIED"),
            (302, {"message": CREDENTIAL}, 502, "RELAY_UNAVAILABLE"),
            (201, {"token": CREDENTIAL}, 502, "RELAY_UNAVAILABLE"),
            (201, {"roundId": ROUND_ID, "totalQuestions": 5, "padding": "a" * (1024 * 1024)},
             502, "RELAY_UNAVAILABLE"),
            (503, {"code": "BANK_UNAVAILABLE", "message": CREDENTIAL}, 503, "BANK_UNAVAILABLE"),
        ]:
            with self.subTest(status=status):
                self.server.reply = (status, payload)
                response = await self.client.post(ROUNDS, headers={"Origin": ORIGIN}, json=SETUP)
                self.assertEqual(response.status_code, expected)
                self.assertEqual(response.json()["code"], code)
                self.assertNotIn(CREDENTIAL, response.text)
                self.assertNotIn("Location", response.headers)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(len(self.server.calls), 5)

    async def test_connection_failure_is_generic_and_not_logged(self):
        with (
            patch.object(http.client.HTTPConnection, "request", side_effect=OSError(CREDENTIAL)),
            patch.object(logging.getLogger("httpx"), "disabled", True),
            self.assertNoLogs(),
        ):
            response = await self.client.put(
                f"{ROUNDS}/answers/easy.0", headers=REQUEST_ROUND | {"Origin": ORIGIN},
                json={"choiceId": CHOICE},
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["code"], "RELAY_UNAVAILABLE")
        self.assertNotIn(CREDENTIAL, response.text)

    async def test_existing_gui_assets_do_not_configure_proxy_or_credentials(self):
        for path in ("/", "/styles.css", "/round.mjs"):
            response = await self.client.get(path)
            self.assertEqual(response.status_code, 200)
            for value in ("8080", "run.app", "Authorization", "GOOGLE_APPLICATION_CREDENTIALS"):
                self.assertNotIn(value, response.text)
        self.assertIn('name="trivia-api-base" content=""', (await self.client.get("/")).text)
        self.assertEqual(self.server.calls, [])


@unittest.skipUnless(os.getenv("TRIVIA_TEST_RELAY_BROWSER") == "1", "opt-in Chromium relay play")
class RelayBrowserTest(unittest.TestCase):
    def test_chromium_round_through_fixed_loopback_and_no_storage(self):
        import pyarrow.parquet as pq
        from integration.test_local_browser import LocalBrowserTests, serve, serve_override
        from playwright.sync_api import sync_playwright
        from test_question_bank import fixture_rows, fixture_table

        with sync_playwright() as playwright:
            harness = LocalBrowserTests()
            harness.browser = playwright.chromium.launch()
            try:
                with TemporaryDirectory() as directory:
                    bank = Path(directory) / "synthetic.parquet"
                    pq.write_table(fixture_table(fixture_rows()), bank)
                    with (
                        serve("--bank-path", str(bank), "--port", "8080", port=8080),
                        serve_override("--cloud-relay") as relay_url,
                        harness.isolated_page() as page,
                    ):
                        self.play_round(harness, page, relay_url)
            finally:
                harness.browser.close()

    def play_round(self, harness, page, relay_url):
        requests = []
        page.on("request", requests.append)
        page.goto(relay_url)
        harness.start_round(page, "easy")
        for number in range(1, 6):
            harness.question(page, number)
            harness.assert_no_storage(page)
            harness.answer(page)
        page.locator("#score").wait_for()
        harness.assert_no_storage(page)
        self.assertEqual(sum(ROUNDS in request.url for request in requests), 13)
        for request in requests:
            self.assertTrue(request.url.startswith(relay_url + "/"))
            for header in ("authorization", "proxy-authorization", "cookie"):
                self.assertIsNone(request.header_value(header))


class RelayLauncherTests(unittest.TestCase):
    def test_conflicting_options_fail_before_start(self):
        for args in (("--port", "8080"), ("--bank-path", "unused.parquet")):
            with self.subTest(args=args):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "trivia", "--cloud-relay", *args],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("error: --", result.stderr)
