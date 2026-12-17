"""Process-local rounds over a validated question-bank provider."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from secrets import randbelow, token_urlsafe
from threading import Lock
from time import monotonic
from typing import Protocol

from .question_bank import (
    QUESTIONS_PER_DIFFICULTY,
    ROUND_SIZE,
    BankUnavailableError,
    Question,
    QuestionBank,
)

ROUND_TTL = 30 * 60
ROUND_CAPACITY = 100
# token_urlsafe(32) encodes 32 bytes as 43 unpadded URL-safe characters.
ROUND_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


class BankProvider(Protocol):
    def load(self) -> QuestionBank:
        """Return a validated bank or raise BankUnavailableError."""
        ...


class Failure(Enum):
    INVALID_INPUT = (422, "Check the round request and try again.")
    ANSWER_ALREADY_ACCEPTED = (409, "An answer was already accepted for this question.")
    QUESTION_NOT_CURRENT = (409, "That question is not the current question.")
    ROUND_IN_PROGRESS = (409, "The round is still in progress.")
    ROUND_UNAVAILABLE = (404, "This round is no longer available.")
    BANK_UNAVAILABLE = (503, "The question bank is temporarily unavailable.")
    ROUND_CAPACITY_REACHED = (503, "No new rounds are available right now.")


class RoundError(Exception):
    def __init__(self, failure: Failure):
        super().__init__(failure.name)
        self.failure = failure


@dataclass(frozen=True)
class AcceptedAnswer:
    choice_id: str
    answered_count: int


@dataclass
class _Round:
    questions: tuple[Question, ...]
    expires_at: float
    answers: dict[str, AcceptedAnswer] = field(default_factory=dict)
    score: int = 0


class RoundEngine:
    def __init__(
        self,
        provider: BankProvider,
        *,
        clock: Callable[[], float] = monotonic,
        draw_offset: Callable[[int], int] = randbelow,
    ):
        self._provider = provider
        self._clock = clock
        self._draw_offset = draw_offset
        self._rounds: dict[str, _Round] = {}
        self._lock = Lock()

    def _check_capacity(self, now: float) -> None:
        for round_id in [
            key for key, entry in self._rounds.items() if entry.expires_at <= now
        ]:
            del self._rounds[round_id]
        if len(self._rounds) >= ROUND_CAPACITY:
            raise RoundError(Failure.ROUND_CAPACITY_REACHED)

    def start(self, difficulty: str) -> str:
        with self._lock:
            self._check_capacity(self._clock())
        # A first disk load must not hold up reads/answers for existing rounds.
        try:
            bank = self._provider.load()
        except BankUnavailableError:
            raise RoundError(Failure.BANK_UNAVAILABLE) from None
        with self._lock:
            now = self._clock()
            self._check_capacity(now)
            offset = self._draw_offset(QUESTIONS_PER_DIFFICULTY)
            ordered = bank[difficulty]
            questions = tuple(
                ordered[(offset + index) % QUESTIONS_PER_DIFFICULTY]
                for index in range(ROUND_SIZE)
            )
            round_id = token_urlsafe(32)
            while round_id in self._rounds:
                round_id = token_urlsafe(32)
            self._rounds[round_id] = _Round(questions, now + ROUND_TTL)
            return round_id

    def _live_round(self, round_id: str, now: float) -> _Round:
        entry = self._rounds.get(round_id)
        if entry is not None:
            if entry.expires_at > now:
                return entry
            del self._rounds[round_id]
        raise RoundError(Failure.ROUND_UNAVAILABLE)

    def current(self, round_id: str) -> tuple[int, Question] | None:
        with self._lock:
            entry = self._live_round(round_id, self._clock())
            answered = len(entry.answers)
            if answered == ROUND_SIZE:
                return None
            return answered + 1, entry.questions[answered]

    def answer(self, round_id: str, question_id: str, choice_id: str) -> AcceptedAnswer:
        with self._lock:
            now = self._clock()
            entry = self._live_round(round_id, now)
            previous = entry.answers.get(question_id)
            if previous is not None:
                if previous.choice_id != choice_id:
                    raise RoundError(Failure.ANSWER_ALREADY_ACCEPTED)
                return previous

            answered = len(entry.answers)
            if answered == ROUND_SIZE or entry.questions[answered].question_id != question_id:
                raise RoundError(Failure.QUESTION_NOT_CURRENT)
            question = entry.questions[answered]
            if not any(choice.choice_id == choice_id for choice in question.choices):
                raise RoundError(Failure.INVALID_INPUT)

            receipt = AcceptedAnswer(choice_id, answered + 1)
            entry.answers[question_id] = receipt
            entry.score += choice_id == question.correct_choice_id
            entry.expires_at = now + ROUND_TTL
            return receipt

    def result(self, round_id: str) -> int:
        with self._lock:
            entry = self._live_round(round_id, self._clock())
            if len(entry.answers) != ROUND_SIZE:
                raise RoundError(Failure.ROUND_IN_PROGRESS)
            return entry.score
