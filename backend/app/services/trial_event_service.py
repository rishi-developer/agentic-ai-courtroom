
import json

from sqlalchemy import select, func
from app.database.connection import AsyncSessionLocal
from app.models.trial_event import TrialEvent
from app.models.trial import Trial


async def publish_trial_event(
    trial_id: int,
    event_type: str,
    payload: dict
):
    async with AsyncSessionLocal() as db:

        # Verify trial exists
        trial = await db.get(Trial, trial_id)

        if not trial:
            raise ValueError(f"Trial {trial_id} does not exist")

        # Get the latest event sequence
        result = await db.execute(
            select(
                func.coalesce(func.max(TrialEvent.sequence), 0)
            ).where(
                TrialEvent.trial_id == trial_id
            )
        )

        last_sequence = result.scalar_one()

        event = TrialEvent(
            trial_id=trial_id,
            sequence=last_sequence + 1,
            event_type=event_type,
            payload=json.dumps(payload)
        )

        db.add(event)
        await db.commit()
        await db.refresh(event)

        return event

