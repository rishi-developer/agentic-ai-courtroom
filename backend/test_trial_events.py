import asyncio

from app.services.trial_event_service import publish_trial_event


async def main():

    event = await publish_trial_event(
        trial_id=2,
        event_type="trial_update",
        payload={
            "stage": "evidence_analysis",
            "message": "Evidence analysis started"
        }
    )

    # print("Event saved successfully!")
    # print("Event ID:", event.id)
    # print("Sequence:", event.sequence)
    # print("Event Type:", event.event_type)
    # print("Payload:", event.payload)


if __name__ == "__main__":
    asyncio.run(main())