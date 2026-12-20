import asyncio
import json

from sqlalchemy import select
from app.database.connection import AsyncSessionLocal
from app.models.trial_event import TrialEvent


async def main():
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(TrialEvent)
            .where(TrialEvent.trial_id == 20)
            .order_by(TrialEvent.sequence)
        )

        for event in result.scalars().all():
            print(
                event.sequence,
                event.event_type,
                json.loads(event.payload)
            )


asyncio.run(main())