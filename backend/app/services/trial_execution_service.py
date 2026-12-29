import asyncio
import logging
import time

from app.graph.checkpointer import get_checkpointer
from app.graph.courtroom_graph import compile_courtroom_graph
from app.core.context import trial_id_var
from app.core.errors import TrialRequestError, classify_exception
from app.core.metrics import metrics
from app.services.live_dialogue import (
    StatementStreamCallback,
    dialogue_fields,
    dialogue_relay,
    speaker_info,
)
from app.services.trial_event_service import publish_trial_event
from app.services.trial_status_service import (
    EXECUTING_STATUSES,
    get_trial_status,
    transition_trial_status,
)
from langgraph.types import Command

logger = logging.getLogger(__name__)

# Execution model and its limits
# ------------------------------
# Trials run in-process: execute_trial is a FastAPI BackgroundTask and
# resume_trial runs inside the /resume or /questions request. LangGraph
# saves a checkpoint after every node, but nothing re-runs a trial
# automatically. If the process stops mid-execution:
#   * graceful shutdown cancels the task; the trial is marked "failed" with
#     error_code "execution_interrupted" (see _record_failure);
#   * a crash or kill leaves the trial in "running"/"in_progress"; it is
#     reported at the next startup (see app.main lifespan) and can be marked
#     failed automatically with MARK_ORPHANED_TRIALS_FAILED_ON_STARTUP.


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

    token = trial_id_var.set(trial_id)

    try:
        # Atomic claim: only a pending trial can start, and only once, even
        # if the task is scheduled twice or by several workers.
        try:
            claimed = await transition_trial_status(
                trial_id, "running",
                from_statuses=("pending",),
                mark_started=True,
            )
        except Exception:
            metrics.inc("background_task_failures")
            logger.exception("Trial %s could not be started", trial_id)
            return

        if not claimed:
            metrics.inc("duplicate_executions_prevented")
            logger.warning(
                "Trial %s was not executed: it is not pending "
                "(duplicate or stale execution request)",
                trial_id,
            )
            return

        # Background task: failures are recorded on the trial, not raised.
        await _run_trial_segment(
            trial_id, initial_state, kind="execute", raise_on_failure=False
        )

    finally:
        trial_id_var.reset(token)


async def resume_trial(trial_id: int, user_response: dict):

    token = trial_id_var.set(trial_id)

    try:
        # Validation happens before execution and never marks the trial as
        # failed. The claim is atomic, so concurrent resumes cannot both run.
        claimed = await transition_trial_status(
            trial_id, "running",
            from_statuses=("waiting_for_user",),
        )

        if not claimed:
            status = await get_trial_status(trial_id)

            if status is None:
                raise TrialRequestError("Trial not found")

            metrics.inc("resume_rejected", status=status)
            logger.warning(
                "Resume rejected for trial %s: status is %s", trial_id, status
            )
            raise TrialRequestError(
                "Trial is not waiting for user interaction"
            )

        metrics.inc("trial_resumes", action=user_response.get("action"))

        await _run_trial_segment(
            trial_id,
            Command(resume=user_response),
            kind="resume",
            user_response=user_response,
            raise_on_failure=True,
        )

    finally:
        trial_id_var.reset(token)


async def _run_trial_segment(
    trial_id: int,
    graph_input,
    *,
    kind: str,
    user_response: dict | None = None,
    raise_on_failure: bool,
):
    """Run the graph until it finishes or pauses, then record the outcome."""
    started = time.perf_counter()
    usage_before = metrics.trial_usage(trial_id)

    metrics.inc("trial_executions_started", kind=kind)
    metrics.execution_started(trial_id, kind)
    logger.info("Trial %s %s started", trial_id, kind)

    outcome = "failed"

    try:
        interrupted = await _stream_graph(trial_id, graph_input, user_response or {})

        if interrupted:
            await transition_trial_status(trial_id, "waiting_for_user")

            await publish_trial_event(
                trial_id=trial_id,
                event_type="trial_paused",
                payload={
                    "stage": "waiting_for_user",
                    "message": "Courtroom is waiting for user interaction."
                }
            )
            outcome = "paused"
            metrics.inc("trials_paused")

        else:
            updated = await transition_trial_status(
                trial_id, "completed", mark_completed=True
            )

            if updated:
                await publish_trial_event(
                    trial_id=trial_id,
                    event_type="trial_completed",
                    payload={
                        "stage": "trial_completed",
                        "message": "Courtroom trial completed successfully"
                    }
                )
            outcome = "completed"
            metrics.inc("trials_completed")

    except asyncio.CancelledError:
        # Raised on application shutdown (or task cancellation). Not an
        # Exception subclass, so it needs its own handler.
        outcome = "interrupted"
        logger.error(
            "Trial %s %s was cancelled before finishing (application "
            "shutdown?); recording it as failed",
            trial_id, kind,
        )
        await _record_failure(trial_id, None, kind)
        raise

    except Exception as exc:
        logger.exception("Trial %s %s failed", trial_id, kind)
        await _record_failure(trial_id, exc, kind)

        if raise_on_failure:
            raise

    finally:
        duration = time.perf_counter() - started
        metrics.execution_finished(trial_id)
        metrics.observe("trial_segment_duration", duration, kind=kind, outcome=outcome)

        usage_after = metrics.trial_usage(trial_id)
        logger.info(
            "Trial %s %s %s in %.1fs (LLM requests=%s, input_tokens=%s, "
            "output_tokens=%s, estimated_cost_usd=%s)",
            trial_id, kind, outcome, duration,
            usage_after["requests"] - usage_before["requests"],
            usage_after["input_tokens"] - usage_before["input_tokens"],
            usage_after["output_tokens"] - usage_before["output_tokens"],
            usage_after["estimated_cost_usd"],
        )


async def _stream_graph(trial_id: int, graph_input, user_response: dict) -> bool:
    """Stream node updates and publish them. Returns True if interrupted."""
    config = {
        "configurable": {
            "thread_id": str(trial_id)
        }
    }

    interrupted = False
    last_update = time.perf_counter()

    try:
        async for checkpointer in get_checkpointer():

            graph = compile_courtroom_graph(
                checkpointer=checkpointer
            )

            # "updates" is the completed-node output published below, as
            # before. "tasks" (node started) feeds the in-memory live dialogue
            # relay; "messages" makes LangChain stream the model calls, whose
            # final statements StatementStreamCallback relays (live_dialogue.py).
            async for item in graph.astream(
                graph_input,
                config={
                    **config,
                    "callbacks": [StatementStreamCallback(trial_id)],
                },
                stream_mode=GRAPH_STREAM_MODES
            ):
                mode, update = _split_stream_item(item)

                if mode == "tasks":
                    _relay_task_start(trial_id, update)
                    continue

                if mode == "messages":
                    continue  # tokens are relayed by StatementStreamCallback

                if mode != "updates" or not isinstance(update, dict):
                    continue

                was_interrupt, last_update = await _publish_update(
                    trial_id, update, user_response, last_update
                )
                interrupted = interrupted or was_interrupt

            break
    finally:
        dialogue_relay.finish(trial_id)

    return interrupted


GRAPH_STREAM_MODES = ["updates", "tasks", "messages"]


def _split_stream_item(item):
    """(mode, payload) for multi-mode streams; a bare dict is an update."""
    if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
        return item
    return "updates", item


def _relay_task_start(trial_id: int, task) -> None:
    # A task-start payload has "input"; the task-result payload has "result".
    if not isinstance(task, dict) or "input" not in task or "result" in task:
        return
    node = task.get("name")
    info = speaker_info(node, task.get("input"))
    if info:
        dialogue_relay.begin(trial_id, str(task.get("id")), node, info)


async def _publish_update(trial_id, update, user_response, last_update) -> tuple[bool, float]:
    """Publish one completed-node update.

    Returns (was_interrupt, last_update) so node durations are measured
    exactly as before.
    """
    # Detect LangGraph interrupt
    if "__interrupt__" in update:
        for interruption in update["__interrupt__"]:
            await publish_trial_event(
                trial_id=trial_id,
                event_type="user_interaction_required",
                payload=interruption.value
            )

        return True, last_update

    for node_name, node_output in update.items():

        # Nodes run one after another, so the time since the previous
        # update is this node's duration (including its checkpoint).
        now = time.perf_counter()
        metrics.observe("node_duration", now - last_update, node=node_name)
        logger.info(
            "Trial %s node %s completed in %.2fs",
            trial_id, node_name, now - last_update,
        )
        last_update = now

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
                    "answer": (node_output.get("user_input") or {}).get("answer"),
                    "message": "Judge answered the user's question."
                }
            )

        else:
            # Speaking nodes also carry the completed agent output
            # (additive fields); other payloads are unchanged.
            utterance = dialogue_relay.active(trial_id, node_name)
            await publish_trial_event(
                trial_id=trial_id,
                event_type="trial_update",
                payload={
                    "node": node_name,
                    "stage": stage,
                    "message": (
                        f"{node_name.replace('_', ' ').title()} "
                        "completed"
                    ),
                    **dialogue_fields(node_name, node_output, utterance),
                }
            )
            if utterance is not None:
                dialogue_relay.finish(trial_id, utterance.stream_id)

    return False, last_update


async def _record_failure(trial_id: int, exc: BaseException | None, kind: str):
    """Mark the trial failed and publish trial_failed. Never raises."""
    error_code = (
        classify_exception(exc).code if exc is not None else "execution_interrupted"
    )

    metrics.inc("trials_failed", kind=kind, code=error_code)

    # Only an executing trial is marked failed: a trial whose verdict was
    # already persisted (status "completed") keeps that status.
    try:
        status = await get_trial_status(trial_id)
    except Exception:
        status = None
        logger.exception("Could not read status of failed trial %s", trial_id)

    if status is not None and status not in EXECUTING_STATUSES:
        logger.warning(
            "Trial %s was not marked failed: its status is %s", trial_id, status
        )
        return

    # The event is published before the status changes (as before), so the
    # SSE stream delivers trial_failed before it sees the final status.
    try:
        await publish_trial_event(
            trial_id=trial_id,
            event_type="trial_failed",
            payload={
                "stage": "trial_failed",
                "message": "Trial execution failed",
                "error_code": error_code
            }
        )
    except Exception:
        logger.exception("Failed to publish trial failure event for trial %s", trial_id)

    try:
        await transition_trial_status(
            trial_id, "failed", from_statuses=EXECUTING_STATUSES
        )
    except Exception:
        metrics.inc("background_task_failures")
        logger.exception("Could not record failure of trial %s", trial_id)
