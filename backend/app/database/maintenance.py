"""Startup reconciliation between the application and checkpoint databases.

The application database (trials) and the LangGraph checkpoint database are
separate SQLite files, so no operation spanning both can be atomic. These
helpers detect leftovers from interrupted operations and, when explicitly
enabled, repair them.
"""
import logging

from sqlalchemy import select

from app.database import connection
from app.graph import checkpointer as checkpointer_module
from app.models.trial import Trial
from app.services.trial_status_service import (
    find_orphaned_trials,
    transition_trial_status,
    EXECUTING_STATUSES,
)

logger = logging.getLogger(__name__)


async def reconcile_orphaned_trials(mark_failed: bool) -> list[int]:
    """Report trials left 'executing' by a previous process.

    At startup no execution can be running in this process. In a
    single-process deployment such trials were lost (crash or kill). With
    several workers another process may genuinely be running them, which is
    why marking them failed is opt-in.
    """
    orphaned = await find_orphaned_trials()

    if not orphaned:
        return []

    ids = [trial_id for trial_id, _ in orphaned]
    logger.warning(
        "%s trial(s) are recorded as executing but no execution is running "
        "in this process (likely interrupted by a restart): %s",
        len(ids), ", ".join(f"{i}:{s}" for i, s in orphaned),
    )

    if mark_failed:
        for trial_id in ids:
            await transition_trial_status(
                trial_id, "failed", from_statuses=EXECUTING_STATUSES
            )
        logger.warning("Marked %s orphaned trial(s) as failed", len(ids))

    return ids


async def find_orphaned_checkpoint_threads() -> list[str]:
    """Checkpoint threads whose trial no longer exists (e.g. failed cleanup)."""
    async with connection.AsyncSessionLocal() as db:
        result = await db.execute(select(Trial.id))
        trial_ids = {str(trial_id) for trial_id in result.scalars()}

    threads: list[str] = []
    async for saver in checkpointer_module.get_checkpointer():
        await saver.setup()
        async with saver.conn.execute(
            "SELECT DISTINCT thread_id FROM checkpoints"
        ) as cursor:
            threads = [row[0] async for row in cursor]
        break

    return sorted(set(threads) - trial_ids, key=lambda t: (len(t), t))


async def reconcile_orphaned_checkpoints(delete: bool) -> list[str]:
    orphaned = await find_orphaned_checkpoint_threads()

    if not orphaned:
        return []

    logger.warning(
        "%s checkpoint thread(s) have no matching trial: %s",
        len(orphaned), ", ".join(orphaned),
    )

    if delete:
        async for saver in checkpointer_module.get_checkpointer():
            for thread_id in orphaned:
                await saver.adelete_thread(thread_id)
            break
        logger.warning("Deleted %s orphaned checkpoint thread(s)", len(orphaned))

    return orphaned
