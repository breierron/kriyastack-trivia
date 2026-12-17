"""Validate the HLTD question-bank contract and load a local file once."""

import os
import re
from collections.abc import Mapping
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from types import MappingProxyType
from typing import BinaryIO

import pyarrow as pa
import pyarrow.parquet as pq

DIFFICULTIES = ("easy", "medium", "hard")
SUBJECTS = frozenset({"laboratory_science", "computer_engineering"})
QUESTIONS_PER_DIFFICULTY = 25
ROUND_SIZE = 5
_SAFE_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")

BANK_SCHEMA = pa.schema([
    pa.field("question_id", pa.string(), nullable=False),
    pa.field("difficulty", pa.string(), nullable=False),
    pa.field("position", pa.int32(), nullable=False),
    pa.field("subject", pa.string(), nullable=False),
    pa.field("prompt", pa.string(), nullable=False),
    pa.field("choices", pa.list_(pa.field("element", pa.struct([
        pa.field("choice_id", pa.string(), nullable=False),
        pa.field("text", pa.string(), nullable=False),
    ]), nullable=False)), nullable=False),
    pa.field("correct_choice_id", pa.string(), nullable=False),
])


class BankValidationError(ValueError):
    """The input does not satisfy the question-bank contract."""


class BankUnavailableError(Exception):
    """No validated bank was available to the backend."""


@dataclass(frozen=True)
class Choice:
    choice_id: str
    text: str


@dataclass(frozen=True)
class Question:
    question_id: str
    difficulty: str
    position: int
    subject: str
    prompt: str
    choices: tuple[Choice, ...]
    correct_choice_id: str


QuestionBank = Mapping[str, tuple[Question, ...]]


def _required_fields_match(actual, expected):
    by_name = {field.name: field for field in actual}
    return (
        len(actual) == len(expected) == len(by_name)
        and all(
            field.name in by_name
            and _required_type_matches(by_name[field.name], field)
            for field in expected
        )
    )


def _required_type_matches(actual: pa.Field, expected: pa.Field) -> bool:
    if actual.nullable:
        return False
    data_type, expected_type = actual.type, expected.type
    if pa.types.is_list(expected_type):
        # Arrow and Parquet writers may use different list element names.
        return pa.types.is_list(data_type) and _required_type_matches(
            data_type.value_field, expected_type.value_field
        )
    if pa.types.is_struct(expected_type):
        return pa.types.is_struct(data_type) and _required_fields_match(
            data_type, expected_type
        )
    return data_type == expected_type


def _nonblank(value: str | None) -> bool:
    return value is not None and bool(value.strip())


def _validate_question(row) -> Question:
    question_id = row["question_id"]
    if (question_id is None or question_id in {".", ".."}
            or not _SAFE_SEGMENT.fullmatch(question_id)):
        raise BankValidationError("Invalid question ID.")

    difficulty, position, subject = row["difficulty"], row["position"], row["subject"]
    if difficulty not in DIFFICULTIES or subject not in SUBJECTS:
        raise BankValidationError("Invalid difficulty or subject.")
    if position is None or not 0 <= position < QUESTIONS_PER_DIFFICULTY:
        raise BankValidationError("Invalid question position.")
    if not _nonblank(row["prompt"]):
        raise BankValidationError("A question prompt is required.")

    raw_choices = row["choices"]
    if raw_choices is None or len(raw_choices) != 4:
        raise BankValidationError("Exactly four choices are required.")
    choices = []
    choice_ids = set()
    for choice in raw_choices:
        if choice is None or not _nonblank(choice["choice_id"]) or not _nonblank(choice["text"]):
            raise BankValidationError("Choice ID and text are required.")
        if choice["choice_id"] in choice_ids:
            raise BankValidationError("Duplicate choice ID.")
        choice_ids.add(choice["choice_id"])
        choices.append(Choice(choice["choice_id"], choice["text"]))

    correct_choice_id = row["correct_choice_id"]
    if correct_choice_id not in choice_ids:
        raise BankValidationError("The answer key must match a choice ID.")
    return Question(
        question_id, difficulty, position, subject, row["prompt"], tuple(choices),
        correct_choice_id,
    )


def validate_question_bank(table: pa.Table) -> QuestionBank:
    """Return a read-only bank ordered by stored position, or raise without a bank."""
    if not _required_fields_match(table.schema, BANK_SCHEMA):
        raise BankValidationError("Incompatible question bank schema.")
    if table.num_rows != len(DIFFICULTIES) * QUESTIONS_PER_DIFFICULTY:
        raise BankValidationError("Unexpected question count.")

    try:
        rows = table.to_pylist()
    except UnicodeDecodeError:
        rows = None
    if rows is None:
        # Don't retain the decoder exception, which holds the input bytes.
        raise BankValidationError("Question bank contains invalid UTF-8.")

    by_position: dict[str, dict[int, Question]] = {name: {} for name in DIFFICULTIES}
    question_ids = set()
    for row in rows:
        question = _validate_question(row)
        if question.question_id in question_ids:
            raise BankValidationError("Duplicate question ID.")
        question_ids.add(question.question_id)
        positions = by_position[question.difficulty]
        if question.position in positions:
            raise BankValidationError("Duplicate position at a difficulty.")
        positions[question.position] = question

    ordered = {}
    for difficulty, positions in by_position.items():
        if len(positions) != QUESTIONS_PER_DIFFICULTY:
            raise BankValidationError("Missing positions at a difficulty.")
        questions = tuple(positions[index] for index in range(QUESTIONS_PER_DIFFICULTY))
        for start in range(QUESTIONS_PER_DIFFICULTY):
            subjects = {
                questions[(start + offset) % QUESTIONS_PER_DIFFICULTY].subject
                for offset in range(ROUND_SIZE)
            }
            if subjects != SUBJECTS:
                raise BankValidationError("A round window does not cover both subjects.")
        ordered[difficulty] = questions
    return MappingProxyType(ordered)


def read_parquet_bank(source: BinaryIO) -> QuestionBank:
    """Read and validate a binary Parquet source without exposing its contents."""
    try:
        with pq.ParquetFile(source) as parquet:
            if not _required_fields_match(parquet.schema_arrow, BANK_SCHEMA):
                raise BankValidationError("Incompatible question bank schema.")
            if parquet.metadata.num_rows != len(DIFFICULTIES) * QUESTIONS_PER_DIFFICULTY:
                raise BankValidationError("Unexpected question count.")
            return validate_question_bank(parquet.read())
    except (OSError, ValueError, pa.ArrowException):
        pass
    # Do not expose paths or validation details, even via the exception chain.
    raise BankUnavailableError("Question bank is unavailable.")


def _read_bank(path: Path) -> QuestionBank:
    try:
        with path.open("rb") as source:
            return read_parquet_bank(source)
    except (OSError, ValueError):
        pass
    raise BankUnavailableError("Question bank is unavailable.")


_loads: dict[Path, Future[QuestionBank]] = {}
_loads_lock = Lock()


class DiskQuestionBankProvider:
    """Read one configured local file; share its validated bank in this process."""

    def __init__(self, path: str | os.PathLike[str]):
        self._path = Path(os.path.abspath(path))

    def load(self) -> QuestionBank:
        """Return the cached bank or raise BankUnavailableError on load failure."""
        with _loads_lock:
            pending = _loads.get(self._path)
            if pending is None:
                pending = _loads[self._path] = Future()
                first = True
            else:
                first = False

        if not first:
            return pending.result()

        try:
            bank = _read_bank(self._path)
        except BaseException as error:
            # Wake waiters even on interruption; later calls can retry failures.
            with _loads_lock:
                pending.set_exception(error)
                del _loads[self._path]
            raise
        pending.set_result(bank)
        return bank
