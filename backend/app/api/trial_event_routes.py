
import asyncio
import json

from fastapi import APIRouter, HTTPException, Header
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.database.connection import AsyncSessionLocal
from app.models.trial import Trial
from app.models.trial_event import TrialEvent

router = APIRouter(
    prefix="/api/trials",
    tags=["Trial Events"]
)


@router.get("/{trial_id}/events")
async def stream_trial_events(
    trial_id: int,
    last_event_id: str | None = Header(
        default=None,
        alias="Last-Event-ID"
    )
):

    # Validate trial existence
    async with AsyncSessionLocal() as db:
        trial = await db.get(Trial, trial_id)

        if not trial:
            raise HTTPException(
                status_code=404,
                detail="Trial not found"
            )

    # Determine where to resume streaming
    try:
        last_sequence = int(last_event_id or 0)

        if last_sequence < 0:
            raise ValueError

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid Last-Event-ID"
        )

    async def event_generator():

        nonlocal last_sequence

        heartbeat_counter = 0

        while True:

            async with AsyncSessionLocal() as db:

                # Fetch events after the last received event
                result = await db.execute(
                    select(TrialEvent)
                    .where(
                        TrialEvent.trial_id == trial_id,
                        TrialEvent.sequence > last_sequence
                    )
                    .order_by(TrialEvent.sequence.asc())
                    .limit(100)
                )

                events = result.scalars().all()

                trial = await db.get(Trial, trial_id)
                trial_status = trial.status if trial else None

            if events:

                for event in events:
                    yield (
                        f"id: {event.sequence}\n"
                        f"event: {event.event_type}\n"
                        f"data: {event.payload}\n\n"
                    )

                    last_sequence = event.sequence

                    if event.event_type in (
                        "trial_completed",
                        "trial_failed",
                        "trial_paused"
                    ):
                        break

                heartbeat_counter = 0

            else:

                heartbeat_counter += 1

                # Send heartbeat every 15 seconds
                if heartbeat_counter >= 15:
                    yield ": heartbeat\n\n"
                    heartbeat_counter = 0

            # Stop after all events have been delivered
            if (
                trial_status in ("completed", "failed")
                and not events
            ):
                break

            await asyncio.sleep(1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
