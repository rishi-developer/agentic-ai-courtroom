
import asyncio
import json

from fastapi import APIRouter, HTTPException, Header
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.database.connection import AsyncSessionLocal
from app.models.trial import Trial
from app.models.trial_event import TrialEvent
from app.services.live_dialogue import dialogue_relay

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

        # Live dialogue text (in-memory, not persisted) is delivered while
        # the loop waits between database polls. Live events carry no
        # "id:" line, so they never change the client's Last-Event-ID.
        subscriber = dialogue_relay.subscribe(trial_id)

        try:
            async for chunk in _poll_events(subscriber):
                yield chunk
        finally:
            dialogue_relay.unsubscribe(trial_id, subscriber)

    async def _poll_events(subscriber):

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

            async for live_chunk in _live_events(subscriber.queue, 1.0):
                yield live_chunk

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


async def _live_events(queue: asyncio.Queue, wait_seconds: float):
    """Yield live dialogue events for up to ``wait_seconds`` (the poll interval)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_seconds

    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return
        try:
            item = await asyncio.wait_for(queue.get(), remaining)
        except asyncio.TimeoutError:
            return
        yield (
            f"event: {item['event']}\n"
            f"data: {json.dumps(item['data'])}\n\n"
        )
