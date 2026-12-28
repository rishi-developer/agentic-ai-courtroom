
import json

from sqlalchemy import exists, func, insert, literal, select
from app.core.retry import is_integrity_error, is_transient_db_error, retry_async
from app.database.connection import AsyncSessionLocal
from app.models.trial_event import TrialEvent
from app.models.trial import Trial


def _retryable(exc: BaseException) -> bool:
    # Locks are transient. IntegrityError on (trial_id, sequence) should not
    # happen with the single-statement insert below, but is safe to retry.
    return is_transient_db_error(exc) or is_integrity_error(exc)


async def publish_trial_event(
    trial_id: int,
    event_type: str,
    payload: dict
):
    payload_json = json.dumps(payload)

    # The next sequence number is computed inside the INSERT statement, and
    # the row is only inserted if the trial exists. SQLite executes a single
    # statement atomically, so concurrent publishers cannot read the same
    # MAX(sequence) and collide (they did with a separate SELECT then INSERT).
    next_sequence = (
        select(func.coalesce(func.max(TrialEvent.sequence), 0) + 1)
        .where(TrialEvent.trial_id == trial_id)
        .scalar_subquery()
    )

    statement = (
        insert(TrialEvent)
        .from_select(
            ["trial_id", "sequence", "event_type", "payload"],
            select(
                literal(trial_id),
                next_sequence,
                literal(event_type),
                literal(payload_json),
            ).where(exists().where(Trial.id == trial_id))
        )
        .returning(TrialEvent.id)
    )

    async def _insert_event():
        # Each attempt uses its own session/transaction, so a failed
        # attempt leaves nothing behind.
        async with AsyncSessionLocal() as db:
            event_id = (await db.execute(statement)).scalar_one_or_none()

            if event_id is None:
                await db.rollback()
                raise ValueError(f"Trial {trial_id} does not exist")

            await db.commit()

            return await db.get(TrialEvent, event_id)

    return await retry_async(
        _insert_event,
        retry_if=_retryable,
        description=f"Publish {event_type} event for trial {trial_id}",
    )
