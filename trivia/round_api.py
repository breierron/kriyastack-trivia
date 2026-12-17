"""Importable FastAPI routes; startup and server configuration belong to #12."""

from collections.abc import Callable
from secrets import randbelow
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException

from .question_bank import DIFFICULTIES, ROUND_SIZE
from .rounds import ROUND_ID_PATTERN, BankProvider, Failure, RoundEngine, RoundError


class _StartInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    displayName: str
    difficulty: str


class _AnswerInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    choiceId: str


def _error_response(failure: Failure) -> JSONResponse:
    status, message = failure.value
    return JSONResponse({"code": failure.name, "message": message}, status_code=status)


class _RoundRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route(request: Request):
            try:
                response = await handler(request)
            except RoundError as error:
                response = _error_response(error.failure)
            except RequestValidationError:
                # FastAPI's default response can include the player's input.
                response = _error_response(Failure.INVALID_INPUT)
            except HTTPException as error:
                # FastAPI wraps other JSON decoder failures in a body-parsing 400.
                if error.status_code != 400 or not isinstance(
                    error.__cause__, (UnicodeDecodeError, RecursionError)
                ):
                    raise
                response = _error_response(Failure.INVALID_INPUT)
            response.headers["Cache-Control"] = "no-store"
            return response

        return route


def _round_id(values: Annotated[list[str], Header(alias="X-Round-ID")]) -> str:
    if len(values) != 1 or not ROUND_ID_PATTERN.fullmatch(values[0]):
        raise RoundError(Failure.INVALID_INPUT)
    return values[0]


def create_round_router(
    provider: BankProvider,
    *,
    clock: Callable[[], float] = monotonic,
    draw_offset: Callable[[int], int] = randbelow,
) -> APIRouter:
    """Create one rounds router (and its in-memory store) per serving process."""
    engine = RoundEngine(provider, clock=clock, draw_offset=draw_offset)
    router = APIRouter(prefix="/api/v1/rounds", route_class=_RoundRoute)

    @router.post("", status_code=201)
    def start(payload: _StartInput):
        name = payload.displayName.strip()
        if not 1 <= len(name) <= 40 or payload.difficulty not in DIFFICULTIES:
            raise RoundError(Failure.INVALID_INPUT)
        return {"roundId": engine.start(payload.difficulty), "totalQuestions": ROUND_SIZE}

    @router.get("/current-question")
    def current(round_id: str = Depends(_round_id)):
        current_question = engine.current(round_id)
        if current_question is None:
            return {"state": "complete"}
        number, question = current_question
        return {
            "state": "active",
            "questionNumber": number,
            "totalQuestions": ROUND_SIZE,
            "questionId": question.question_id,
            "prompt": question.prompt,
            "choices": [
                {"choiceId": choice.choice_id, "text": choice.text}
                for choice in question.choices
            ],
        }

    @router.put("/answers/{questionId}")
    def answer(
        question_id: Annotated[str, Path(alias="questionId")],
        payload: _AnswerInput,
        round_id: str = Depends(_round_id),
    ):
        receipt = engine.answer(round_id, question_id, payload.choiceId)
        return {
            "questionId": question_id,
            "answeredCount": receipt.answered_count,
            "state": "complete" if receipt.answered_count == ROUND_SIZE else "active",
        }

    @router.get("/result")
    def result(round_id: str = Depends(_round_id)):
        return {"correctCount": engine.result(round_id), "totalQuestions": ROUND_SIZE}

    return router
