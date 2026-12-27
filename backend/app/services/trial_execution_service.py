import logging

from app.graph.checkpointer import get_checkpointer
from app.graph.courtroom_graph import compile_courtroom_graph
from app.database.connection import AsyncSessionLocal
from app.models.trial import Trial
from app.services.trial_event_service import publish_trial_event
from langgraph.types import Command
from datetime import datetime, timezone

logger = logging.getLogger(__name__)



async def execute_trial(case_id: int, trial_id: int):

    initial_state = {
        "case_id": case_id,
        "trial_id": trial_id,
        "case_details": {},
        "suspects": [],
        "evidence": [],
        "witnesses": [],
        "current_stage": "created",
        "trial_status": "pending",
        "current_round": 1,
        "debate_count": 0,
        "arguments": [],
        "testimonies": [],
        "evidence_findings": [],
        "judge_evaluation": None,
        "selected_witness_id": None,
        "witness_index": 0,
        "questions_for_current_witness": 0,
        "current_questioner": None,
        "current_question": None,
        "prosecutor_questions": 0,
        "defense_questions": 0,
        "user_input": None,
        "pending_user_action": None,
        "investigation_count": 0,
        "verdict": None,
        "error": None
    }

    config = {
        "configurable": {
            "thread_id": str(trial_id)
        }
    }

    try:

        async with AsyncSessionLocal() as db:
            trial = await db.get(Trial, trial_id)

            if trial:
                trial.status = "running"
                await db.commit()


            interrupted = False
            async for checkpointer in get_checkpointer():

                graph = compile_courtroom_graph(
                    checkpointer=checkpointer
                )

                # Stream updates from individual graph nodes
                async for update in graph.astream(
                    initial_state,
                    config=config,
                    stream_mode="updates"
                ):

                    # Detect LangGraph interrupt
                    if "__interrupt__" in update:
                        interrupted = True

                        interrupts = update["__interrupt__"]

                        for interruption in interrupts:
                            interrupt_data = interruption.value

                            await publish_trial_event(
                                trial_id=trial_id,
                                event_type="user_interaction_required",
                                payload=interrupt_data
                            )

                        continue

                    for node_name, node_output in update.items():

                        if not isinstance(node_output, dict):
                            continue

                        stage = node_output.get(
                            "current_stage",
                            node_name
                        )

                        await publish_trial_event(
                            trial_id=trial_id,
                            event_type="trial_update",
                            payload={
                                "node": node_name,
                                "stage": stage,
                                "message": (
                                    f"{node_name.replace('_', ' ').title()} "
                                    "completed"
                                )
                            }
                        )


                break

            # Publish completion event
            if interrupted:

                async with AsyncSessionLocal() as db:
                    trial = await db.get(Trial, trial_id)

                    if trial:
                        trial.status = "waiting_for_user"
                        await db.commit()

                await publish_trial_event(
                    trial_id=trial_id,
                    event_type="trial_paused",
                    payload={
                        "stage": "waiting_for_user",
                        "message": "Courtroom is waiting for user interaction."
                    }
                )

            else:

                async with AsyncSessionLocal() as db:
                    trial = await db.get(Trial, trial_id)

                    if trial:
                        trial.status = "completed"
                        trial.completed_at = datetime.now(timezone.utc)
                        await db.commit()

                        await publish_trial_event(
                            trial_id=trial_id,
                            event_type="trial_completed",
                            payload={
                                "stage": "trial_completed",
                                "message": "Courtroom trial completed successfully"
                            }
                        )

    except Exception:

        logger.exception(
            "Trial execution failed. Trial ID: %s",
            trial_id
        )

        try:
            await publish_trial_event(
                trial_id=trial_id,
                event_type="trial_failed",
                payload={
                    "stage": "trial_failed",
                    "message": "Trial execution failed"
                }
            )
        except Exception:
            logger.exception("Failed to publish trial failure event")

        async with AsyncSessionLocal() as db:
            trial = await db.get(Trial, trial_id)

            if trial:
                trial.status = "failed"
                await db.commit()





async def resume_trial(trial_id: int, user_response: dict):

    config = {
        "configurable": {
            "thread_id": str(trial_id)
        }
    }

    try:
        # Validate trial status
        async with AsyncSessionLocal() as db:
            trial = await db.get(Trial, trial_id)

            if not trial:
                raise ValueError("Trial not found")

            if trial.status != "waiting_for_user":
                raise ValueError(
                    "Trial is not waiting for user interaction"
                )

            trial.status = "running"
            await db.commit()

        interrupted = False

        async for checkpointer in get_checkpointer():

            graph = compile_courtroom_graph(
                checkpointer=checkpointer
            )


            async for update in graph.astream(
                Command(resume=user_response),
                config=config,
                stream_mode="updates"
            ):
                if "__interrupt__" in update:
                    interrupted = True

                    for interruption in update["__interrupt__"]:
                        await publish_trial_event(
                            trial_id=trial_id,
                            event_type="user_interaction_required",
                            payload=interruption.value
                        )

                    continue

                for node_name, node_output in update.items():

                    if not isinstance(node_output, dict):
                        continue

                    stage = node_output.get("current_stage", node_name)

                    # Publish the user's interaction completion.
                    if node_name == "user_interaction":
                        await publish_trial_event(
                            trial_id=trial_id,
                            event_type="user_interaction_completed",
                            payload={
                                "stage": stage,
                                "action": user_response.get("action"),
                                "message": "User interaction completed."
                            }
                        )

                    # Publish the judge's answer separately.
                    elif node_name == "answer_user_question":
                        await publish_trial_event(
                            trial_id=trial_id,
                            event_type="judge_answer",
                            payload={
                                "stage": stage,
                                "question": user_response.get("question"),
                                "answer": node_output.get("user_input", {}).get("answer"),
                                "message": "Judge answered the user's question."
                            }
                        )

                    else:
                        await publish_trial_event(
                            trial_id=trial_id,
                            event_type="trial_update",
                            payload={
                                "node": node_name,
                                "stage": stage,
                                "message": f"{node_name.replace('_', ' ').title()} completed"
                            }
                        )


            break

        if interrupted:

            async with AsyncSessionLocal() as db:
                trial = await db.get(Trial, trial_id)

                if trial:
                    trial.status = "waiting_for_user"
                    await db.commit()

            await publish_trial_event(
                trial_id=trial_id,
                event_type="trial_paused",
                payload={
                    "stage": "waiting_for_user",
                    "message": "Courtroom is waiting for user interaction."
                }
            )

        else:

            async with AsyncSessionLocal() as db:
                trial = await db.get(Trial, trial_id)

                if trial:
                    trial.status = "completed"
                    trial.completed_at = datetime.now(timezone.utc)
                    await db.commit()

                await publish_trial_event(
                    trial_id=trial_id,
                    event_type="trial_completed",
                    payload={
                        "stage": "trial_completed",
                        "message": "Courtroom trial completed successfully"
                    }
                )

    except Exception:

        logger.exception(
            "Trial resume failed. Trial ID: %s",
            trial_id
        )

        await publish_trial_event(
            trial_id=trial_id,
            event_type="trial_failed",
            payload={
                "stage": "trial_failed",
                "message": "Trial execution failed"
            }
        )

        async with AsyncSessionLocal() as db:
            trial = await db.get(Trial, trial_id)

            if trial:
                trial.status = "failed"
                await db.commit()

        raise
