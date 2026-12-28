"""13.2 – retry with exponential backoff and jitter (database layer)."""
import sqlite3

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.metrics import metrics
from app.core.retry import backoff_delay, is_transient_db_error, retry_async



def _locked():
    return OperationalError("UPDATE trials", {}, sqlite3.OperationalError("database is locked"))


class _Recorder:
    def __init__(self):
        self.delays = []

    async def __call__(self, delay):
        self.delays.append(delay)


@pytest.mark.asyncio(loop_scope="session")
async def test_transient_failure_then_success():
    metrics.reset()
    calls = {"n": 0}
    sleep = _Recorder()

    async def operation():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _locked()
        return "ok"

    result = await retry_async(operation, attempts=3, base_delay=0.1, max_delay=1, sleep=sleep)

    assert result == "ok"
    assert calls["n"] == 3
    assert len(sleep.delays) == 2
    assert metrics.counter("db_retries") == 2


@pytest.mark.asyncio(loop_scope="session")
async def test_retry_exhaustion_raises_last_error():
    metrics.reset()
    calls = {"n": 0}

    async def operation():
        calls["n"] += 1
        raise _locked()

    with pytest.raises(OperationalError):
        await retry_async(operation, attempts=3, base_delay=0.01, sleep=_Recorder())

    assert calls["n"] == 3  # bounded, never infinite
    assert metrics.counter("db_retry_exhausted") == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_permanent_error_is_not_retried():
    calls = {"n": 0}
    sleep = _Recorder()

    async def operation():
        calls["n"] += 1
        raise ValueError("invalid input")

    with pytest.raises(ValueError):
        await retry_async(operation, attempts=5, sleep=sleep)

    assert calls["n"] == 1
    assert sleep.delays == []


@pytest.mark.asyncio(loop_scope="session")
async def test_integrity_error_is_not_transient_by_default():
    error = IntegrityError("INSERT", {}, sqlite3.IntegrityError("UNIQUE constraint failed"))
    assert not is_transient_db_error(error)
    assert is_transient_db_error(_locked())
    assert not is_transient_db_error(
        OperationalError("SELECT", {}, sqlite3.OperationalError("no such table: x"))
    )


def test_backoff_is_exponential_capped_and_jittered():
    # rng=1.0 gives the ceiling: base * 2^(attempt-1), capped at max_delay.
    ceilings = [backoff_delay(n, 0.1, 1.0, rng=lambda: 1.0) for n in range(1, 7)]
    assert ceilings == pytest.approx([0.1, 0.2, 0.4, 0.8, 1.0, 1.0])

    # Jitter spreads delays between 0 and the ceiling.
    assert backoff_delay(3, 0.1, 1.0, rng=lambda: 0.0) == 0.0
    assert backoff_delay(3, 0.1, 1.0, rng=lambda: 0.5) == pytest.approx(0.2)
