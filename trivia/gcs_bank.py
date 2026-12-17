"""Load only the configured Cloud Storage generation and cache validated data."""

import logging
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from io import BytesIO
from threading import Lock
from time import monotonic

from google.api_core import exceptions as api_errors
from google.auth import exceptions as auth_errors
from google.cloud import storage
from google.cloud.storage.exceptions import DataCorruption, InvalidResponse
from requests.exceptions import RequestException

from .question_bank import BankUnavailableError, QuestionBank, read_parquet_bank

_LOG = logging.getLogger(__name__)
_DOWNLOAD_TIMEOUT = 10.0  # SDK transport timeout, not a whole-load deadline.
_BACKOFF = (1, 2, 4, 8)


@dataclass
class _Load:
    pending: Future[QuestionBank | None] | None = None
    next_attempt: float = 0
    failures: int = 0


_loads: dict[tuple[str, str, int], _Load] = {}
_loads_lock = Lock()


class GCSQuestionBankProvider:
    """Share one in-flight load and one successful cache per pin in this process."""

    def __init__(
        self,
        bucket: str,
        object_name: str,
        generation: int,
        *,
        client_factory: Callable[[], storage.Client] | None = None,
        clock: Callable[[], float] = monotonic,
    ):
        if (not bucket.strip() or not object_name.strip()
                or type(generation) is not int or generation <= 0):
            raise ValueError("A bucket, object name and positive bank generation are required.")
        self._pin = (bucket, object_name, generation)
        self._client_factory = client_factory
        self._clock = clock

    def load(self) -> QuestionBank:
        with _loads_lock:
            entry = _loads.setdefault(self._pin, _Load())
            pending = entry.pending
            first = pending is None
            if first:
                if self._clock() < entry.next_attempt:
                    raise BankUnavailableError("Question bank is unavailable.")
                pending = entry.pending = Future()

        if first:
            bank = None
            try:
                bank = self._download_bank()
            finally:
                # Even interruption releases waiters; a failed load publishes no bank.
                with _loads_lock:
                    if bank is None:
                        entry.next_attempt = self._clock() + _BACKOFF[entry.failures]
                        entry.failures = min(entry.failures + 1, len(_BACKOFF) - 1)
                        entry.pending = None
                    pending.set_result(bank)
        else:
            bank = pending.result()

        if bank is None:
            raise BankUnavailableError("Question bank is unavailable.")
        return bank

    def _download_bank(self) -> QuestionBank | None:
        bucket, object_name, generation = self._pin
        try:
            client = (self._client_factory or storage.Client)()
            blob = client.bucket(bucket).blob(object_name, generation=generation)
            payload = blob.download_as_bytes(
                if_generation_match=generation, retry=None, timeout=_DOWNLOAD_TIMEOUT,
            )
            with BytesIO(payload) as source:
                return read_parquet_bank(source)
        except api_errors.NotFound:
            category = "missing"
        except api_errors.PreconditionFailed:
            category = "generation_mismatch"
        except (api_errors.Forbidden, api_errors.Unauthorized, auth_errors.GoogleAuthError):
            category = "access"
        except (DataCorruption, BankUnavailableError):
            category = "invalid_data"
        except (api_errors.GoogleAPIError, InvalidResponse, RequestException, OSError, ValueError):
            category = "unreadable"
        _LOG.warning("Question bank load failed: %s", category)
        return None
