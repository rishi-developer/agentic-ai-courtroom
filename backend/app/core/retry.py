"""Async retry with exponential backoff and jitter for transient DB errors.

LLM calls are NOT retried here: the OpenAI SDK already retries them
(exponential backoff, jitter, Retry-After). Using this helper around LLM
calls would multiply the retry budget.
"""
import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from app.config.settings import settings
from app.core.metrics import metrics

logger = logging.getLogger(__name__)

T = TypeVar("T")

_TRANSIENT_DB_MESSAGES = (
    "database is locked",
    "database table is locked",
    "database is busy",
    "unable to open database file",
    "disk i/o error",
)


def is_transient_db_error(exc: BaseException) -> bool:
    """True for SQLite lock/busy/IO errors where a retry can succeed."""
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True

    if isinstance(exc, OperationalError):
        message = str(exc.orig if exc.orig is not None else exc).lower()
        return any(text in message for text in _TRANSIENT_DB_MESSAGES)

    return False


def is_integrity_error(exc: BaseException) -> bool:
    return isinstance(exc, IntegrityError)


def backoff_delay(
    attempt: int,
    base_delay: float,
    max_delay: float,
    rng: Callable[[], float] = random.random,
) -> float:
    """Exponential backoff with "full jitter": uniform(0, min(max, base*2^n))."""
    ceiling = min(max_delay, base_delay * (2 ** (attempt - 1)))
    return ceiling * rng()


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    retry_if: Callable[[BaseException], bool] = is_transient_db_error,
    attempts: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    description: str = "operation",
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Run ``operation`` and retry it on transient errors only.

    ``operation`` must be safe to repeat: each attempt should open its own
    session/transaction so a failed attempt leaves nothing behind.
    """
    attempts = attempts or settings.DB_RETRY_ATTEMPTS
    base_delay = settings.DB_RETRY_BASE_DELAY_SECONDS if base_delay is None else base_delay
    max_delay = settings.DB_RETRY_MAX_DELAY_SECONDS if max_delay is None else max_delay

    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except Exception as exc:
            if not retry_if(exc):
                raise

            if attempt >= attempts:
                metrics.inc("db_retry_exhausted")
                logger.error(
                    "%s failed after %s attempts: %s",
                    description, attempts, type(exc).__name__,
                )
                raise

            delay = backoff_delay(attempt, base_delay, max_delay)
            metrics.inc("db_retries")
            logger.warning(
                "%s hit a transient error (%s); retrying in %.3fs (attempt %s of %s)",
                description, type(exc).__name__, delay, attempt + 1, attempts,
            )
            await sleep(delay)

    raise RuntimeError("unreachable")  # pragma: no cover
