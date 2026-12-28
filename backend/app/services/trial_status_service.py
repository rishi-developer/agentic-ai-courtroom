"""Atomic, retry-safe trial status transitions.

Status changes use a single conditional UPDATE ("... WHERE status IN (...)").
The database applies it atomically, so when two requests or two worker
processes race for the same transition exactly one of them succeeds. This
is what prevents duplicate execution and concurrent resumes; an in-memory
lock would only protect a single process.
"""
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select, update

from app.core.retry import retry_async
from app.database import connection
from app.models.trial import Trial

logger = logging.getLogger(__name__)

# Statuses during which the courtroom graph may be executing.
EXECUTING_STATUSES = ("pending", "running", "in_progress")
# Statuses in which a trial is not finished.
ACTIVE_STATUSES = EXECUTING_STATUSES + ("waiting_for_user",)


def _session_factory():
    # Looked up at call time so tests can substitute the session factory.
    return connection.AsyncSessionLocal


async def transition_trial_status(
    trial_id: int,
    to_status: str,
    *,
    from_statuses: tuple[str, ...] | None = None,
    mark_started: bool = False,
    mark_completed: bool = False,
) -> bool:
    """Set the status if the current status is one of ``from_statuses``.

    Returns True if the row was updated. Retried on transient DB errors; the
    update is idempotent, so a retry cannot apply it twice.
    """
    values = {"status": to_status}
    now = datetime.now(timezone.utc)
    if mark_started:
        values["started_at"] = func.coalesce(Trial.started_at, now)
    if mark_completed:
        values["completed_at"] = func.coalesce(Trial.completed_at, now)

    statement = update(Trial).where(Trial.id == trial_id)
    if from_statuses is not None:
        statement = statement.where(Trial.status.in_(from_statuses))
    statement = statement.values(**values).execution_options(synchronize_session=False)

    async def _apply() -> bool:
        async with _session_factory()() as db:
            result = await db.execute(statement)
            await db.commit()
            return result.rowcount == 1

    return await retry_async(
        _apply, description=f"Trial {trial_id} status -> {to_status}"
    )


async def get_trial_status(trial_id: int) -> str | None:
    async def _read():
        async with _session_factory()() as db:
            result = await db.execute(
                select(Trial.status).where(Trial.id == trial_id)
            )
            return result.scalar_one_or_none()

    return await retry_async(_read, description=f"Read trial {trial_id} status")


async def find_orphaned_trials() -> list[tuple[int, str]]:
    """Trials recorded as executing (used at startup, when none can be)."""
    async with _session_factory()() as db:
        result = await db.execute(
            select(Trial.id, Trial.status)
            .where(Trial.status.in_(EXECUTING_STATUSES))
            .order_by(Trial.id)
        )
        return [(row.id, row.status) for row in result]
