"""Relay only the trivia round API to the local Cloud Run CLI proxy."""

import http.client
import json
import re

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from .rounds import Failure, ROUND_ID_PATTERN

PROXY_PORT = 8080
ROUNDS = "/api/v1/rounds"
_ANSWER_PATH = re.compile(rf"{ROUNDS}/answers/([A-Za-z0-9._~-]+)")
_MAX_REQUEST = 16 * 1024
_MAX_RESPONSE = 1024 * 1024
_NO_STORE = {"Cache-Control": "no-store"}
_FAILURES = {failure.name: failure.value for failure in Failure}


def _error(status: int, code: str, message: str) -> Response:
    return JSONResponse(
        {"code": code, "message": message}, status_code=status, headers=_NO_STORE
    )


def _invalid_request() -> Response:
    status, message = Failure.INVALID_INPUT.value
    return _error(status, Failure.INVALID_INPUT.name, message)


def _upstream_failure() -> Response:
    return _error(502, "RELAY_UNAVAILABLE", "The local Cloud Run proxy did not return a game response.")


def _is_game_payload(method: str, path: str, data: dict) -> bool:
    # The intended API owns these values; reject unrelated success envelopes.
    if method == "POST":
        return data.keys() == {"roundId", "totalQuestions"}
    if method == "PUT":
        return data.keys() == {"questionId", "answeredCount", "state"}
    if path == f"{ROUNDS}/result":
        return data.keys() == {"correctCount", "totalQuestions"}
    if data == {"state": "complete"}:
        return True
    return (
        data.keys() == {"state", "questionNumber", "totalQuestions", "questionId", "prompt", "choices"}
        and data["state"] == "active"
        and isinstance(data["choices"], list)
        and all(isinstance(choice, dict) and choice.keys() == {"choiceId", "text"}
                for choice in data["choices"])
    )


def _forward(method: str, path: str, body: bytes | None, headers: dict[str, str]) -> Response:
    # A direct HTTP connection does not use environment proxies or follow redirects.
    connection = http.client.HTTPConnection("127.0.0.1", PROXY_PORT, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers)
        with connection.getresponse() as upstream:
            status = upstream.status
            if status in (401, 403):
                return _error(status, "RELAY_ACCESS_DENIED", "Owner access could not be established.")
            if upstream.headers.get_content_type() != "application/json":
                return _upstream_failure()
            payload = upstream.read(_MAX_RESPONSE + 1)
            if len(payload) > _MAX_RESPONSE:
                return _upstream_failure()
            data = json.loads(payload)
            if not isinstance(data, dict):
                return _upstream_failure()
            if status == (201 if method == "POST" else 200):
                if not _is_game_payload(method, path, data):
                    return _upstream_failure()
                # Reserialize the game body, never copy upstream headers.
                return JSONResponse(data, status, headers=_NO_STORE)
            code = data.get("code")
            if isinstance(code, str) and code in _FAILURES:
                expected_status, message = _FAILURES[code]
                if status == expected_status:
                    return _error(status, code, message)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        # Do not expose transport details, upstream error bodies, or request data.
        pass
    finally:
        connection.close()
    return _upstream_failure()


def install_relay(app: FastAPI, gui_port: int) -> None:
    host = "127.0.0.1" if gui_port == 80 else f"127.0.0.1:{gui_port}"
    origin = f"http://{host}"

    @app.middleware("http")
    async def require_loopback_origin(request: Request, call_next):
        hosts = request.headers.getlist("host")
        origins = request.headers.getlist("origin")
        if hosts != [host] or (origins and origins != [origin]):
            return _error(403, "RELAY_FORBIDDEN", "Use the local trivia GUI address.")
        return await call_next(request)

    @app.post(ROUNDS)
    @app.get(f"{ROUNDS}/current-question")
    @app.get(f"{ROUNDS}/result")
    @app.put(f"{ROUNDS}/answers/{{question_id}}")
    async def relay(request: Request):
        method, path = request.method, request.scope["path"]
        if method == "PUT":
            answer = _ANSWER_PATH.fullmatch(path)
            if answer is None or answer[1] in {".", ".."}:
                return _invalid_request()
        if request.scope["query_string"] or request.scope.get("raw_path") != path.encode("ascii"):
            return _invalid_request()

        # Same-origin browser GETs can omit Origin; writes must supply it.
        sites = request.headers.getlist("sec-fetch-site")
        if (sites and sites != ["same-origin"]) or (method != "GET" and "origin" not in request.headers):
            return _error(403, "RELAY_FORBIDDEN", "Use the local trivia GUI address.")

        headers = {"Accept": "application/json"}
        if method != "POST":
            round_ids = request.headers.getlist("x-round-id")
            if len(round_ids) != 1 or not ROUND_ID_PATTERN.fullmatch(round_ids[0]):
                return _invalid_request()
            headers["X-Round-ID"] = round_ids[0]
        body = None
        if method != "GET":
            types = request.headers.getlist("content-type")
            if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
                return _invalid_request()
            body_buffer = bytearray()
            try:
                async for chunk in request.stream():
                    if len(body_buffer) + len(chunk) > _MAX_REQUEST:
                        return _error(413, "RELAY_REQUEST_TOO_LARGE", "The round request is too large.")
                    body_buffer.extend(chunk)
            except ClientDisconnect:
                return _invalid_request()
            body = bytes(body_buffer)
            headers["Content-Type"] = "application/json"
        return await run_in_threadpool(_forward, method, path, body, headers)
