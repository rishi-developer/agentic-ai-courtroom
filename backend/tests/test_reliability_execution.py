"""13.4 / 13.5 / 13.6 – background execution, resume, duplicates, verdicts.

The courtroom graph is replaced by a scripted fake so status transitions,
events and failure handling are tested without LLM calls. Everything runs
against temporary databases (see conftest.isolated_db).
"""
import asyncio
import json
import sqlite3

import pytest
from langgraph.types import Interrupt
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.core.metrics import metrics
from app.models import TrialEvent, Verdict
from app.services import trial_execution_service as execution
from app.services.verdict_service import save_verdict

pytestmark = pytest.mark.asyncio(loop_scope="session")


class FakeGraph:
    """Yields the scripted updates; an Exception item is raised."""

    def __init__(self, script, gate: asyncio.Event | None = None):
        self.script = script
        self.gate = gate
        self.runs = 0

    async def astream(self, graph_input, config, stream_mode):
        self.runs += 1
        if self.gate is not None:
            await self.gate.wait()
        for item in self.script:
            await asyncio.sleep(0)
            if isinstance(item, BaseException):
                raise item
            yield item


@pytest.fixture
def use_graph(monkeypatch):
    async def fake_checkpointer():
        yield None

    def _use(graph):
        monkeypatch.setattr(execution, "compile_courtroom_graph", lambda checkpointer=None: graph)
        monkeypatch.setattr(execution, "get_checkpointer", fake_checkpointer)
        return graph
    return _use


PAUSE = [
    {"initialize_trial": {"current_stage": "initialization"}},
    {"__interrupt__": (Interrupt(value={
        "message": "Courtroom is waiting for user interaction.",
        "available_actions": ["continue"]}),)},
]
COMPLETE = [{"final_verdict": {"current_stage": "trial_completed"}}]


async def _events(session_factory, trial_id):
    async with session_factory() as db:
        rows = await db.execute(
            select(TrialEvent).where(TrialEvent.trial_id == trial_id).order_by(TrialEvent.sequence)
        )
        return [(e.event_type, json.loads(e.payload)) for e in rows.scalars()]


async def test_successful_execution_completes_trial(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("pending")
    use_graph(FakeGraph(COMPLETE))

    await execution.execute_trial(case_id=1, trial_id=trial_id)

    trial = await get_trial(trial_id)
    assert trial.status == "completed"
    assert trial.started_at is not None and trial.completed_at is not None
    types = [t for t, _ in await _events(isolated_db, trial_id)]
    assert types == ["trial_update", "trial_completed"]
    assert metrics.counter("trials_completed") == 1


async def test_interrupted_execution_waits_for_user(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("pending")
    use_graph(FakeGraph(PAUSE))

    await execution.execute_trial(case_id=1, trial_id=trial_id)

    assert (await get_trial(trial_id)).status == "waiting_for_user"
    types = [t for t, _ in await _events(isolated_db, trial_id)]
    assert types == ["trial_update", "user_interaction_required", "trial_paused"]


async def test_failed_execution_is_recorded_and_not_raised(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("pending")
    use_graph(FakeGraph([{"initialize_trial": {}}, RuntimeError("agent crashed: sk-secretvalue123456")]))

    # A background task must never raise.
    await execution.execute_trial(case_id=1, trial_id=trial_id)

    assert (await get_trial(trial_id)).status == "failed"
    events = await _events(isolated_db, trial_id)
    assert events[-1][0] == "trial_failed"
    payload = events[-1][1]
    assert payload["error_code"] == "internal_error"
    assert "sk-" not in json.dumps(payload)  # no internal details in events


async def test_duplicate_execution_is_prevented(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("pending")
    gate = asyncio.Event()
    graph = use_graph(FakeGraph(COMPLETE, gate=gate))

    first = asyncio.create_task(execution.execute_trial(case_id=1, trial_id=trial_id))
    second = asyncio.create_task(execution.execute_trial(case_id=1, trial_id=trial_id))
    await asyncio.sleep(0.2)
    gate.set()
    await asyncio.gather(first, second)

    assert graph.runs == 1
    assert metrics.counter("duplicate_executions_prevented") == 1
    assert (await get_trial(trial_id)).status == "completed"


async def test_successful_resume(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("waiting_for_user")
    use_graph(FakeGraph([{"user_interaction": {"current_stage": "user_interaction_completed"}}] + PAUSE[1:]))

    await execution.resume_trial(trial_id, {"action": "continue"})

    assert (await get_trial(trial_id)).status == "waiting_for_user"
    types = [t for t, _ in await _events(isolated_db, trial_id)]
    assert types == ["user_interaction_completed", "user_interaction_required", "trial_paused"]


async def test_failed_resume_marks_failed_and_raises(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("waiting_for_user")
    use_graph(FakeGraph([RuntimeError("graph error")]))

    with pytest.raises(RuntimeError):
        await execution.resume_trial(trial_id, {"action": "continue"})

    assert (await get_trial(trial_id)).status == "failed"


async def test_resume_of_non_waiting_trial_does_not_mark_it_failed(make_trial, get_trial, use_graph):
    """Regression: a duplicate 'Continue' used to mark a running trial failed."""
    trial_id = await make_trial("running")
    graph = use_graph(FakeGraph(COMPLETE))

    with pytest.raises(ValueError, match="not waiting for user interaction"):
        await execution.resume_trial(trial_id, {"action": "continue"})

    assert (await get_trial(trial_id)).status == "running"
    assert graph.runs == 0


async def test_resume_of_missing_trial(use_graph):
    use_graph(FakeGraph(COMPLETE))
    with pytest.raises(ValueError, match="Trial not found"):
        await execution.resume_trial(999_999, {"action": "continue"})


async def test_concurrent_resumes_run_once(make_trial, get_trial, use_graph):
    trial_id = await make_trial("waiting_for_user")
    gate = asyncio.Event()
    graph = use_graph(FakeGraph(COMPLETE, gate=gate))

    tasks = [asyncio.create_task(execution.resume_trial(trial_id, {"action": "continue"}))
             for _ in range(3)]
    await asyncio.sleep(0.2)
    gate.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)

    assert graph.runs == 1
    rejected = [r for r in results if isinstance(r, ValueError)]
    assert len(rejected) == 2
    assert (await get_trial(trial_id)).status == "completed"


async def test_legitimate_repeated_resume_is_allowed(make_trial, get_trial, use_graph):
    trial_id = await make_trial("waiting_for_user")
    use_graph(FakeGraph(PAUSE[1:]))

    await execution.resume_trial(trial_id, {"action": "continue"})
    await execution.resume_trial(trial_id, {"action": "continue"})  # paused again: allowed

    assert (await get_trial(trial_id)).status == "waiting_for_user"


async def test_cancellation_records_failure(isolated_db, make_trial, get_trial, use_graph):
    trial_id = await make_trial("pending")
    use_graph(FakeGraph(COMPLETE, gate=asyncio.Event()))  # never released

    task = asyncio.create_task(execution.execute_trial(case_id=1, trial_id=trial_id))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert (await get_trial(trial_id)).status == "failed"
    events = await _events(isolated_db, trial_id)
    assert events[-1][1]["error_code"] == "execution_interrupted"


async def test_failure_after_verdict_keeps_completed_status(isolated_db, make_trial, get_trial, use_graph, monkeypatch):
    trial_id = await make_trial("running")
    async with isolated_db() as db:
        await save_verdict(db, trial_id, _verdict())

    await execution._record_failure(trial_id, RuntimeError("late failure"), "execute")

    assert (await get_trial(trial_id)).status == "completed"


async def test_transient_db_lock_during_status_update_is_retried(make_trial, get_trial, use_graph, monkeypatch):
    trial_id = await make_trial("pending")
    use_graph(FakeGraph(COMPLETE))

    from app.services import trial_status_service
    real_factory = trial_status_service._session_factory
    failures = {"left": 1}

    class FlakySession:
        def __init__(self, inner):
            self.inner = inner

        async def __aenter__(self):
            self.session = await self.inner.__aenter__()
            return self

        async def __aexit__(self, *exc):
            return await self.inner.__aexit__(*exc)

        async def execute(self, *args, **kwargs):
            if failures["left"]:
                failures["left"] -= 1
                raise OperationalError("UPDATE", {}, sqlite3.OperationalError("database is locked"))
            return await self.session.execute(*args, **kwargs)

        async def commit(self):
            await self.session.commit()

    monkeypatch.setattr(
        trial_status_service, "_session_factory",
        lambda: (lambda: FlakySession(real_factory()())),
    )

    await execution.execute_trial(case_id=1, trial_id=trial_id)

    assert (await get_trial(trial_id)).status == "completed"
    assert metrics.counter("db_retries") >= 1


def _verdict(outcome="not_proven"):
    return {
        "outcome": outcome, "accused": "Alex",
        "prosecution_assessment": "p", "defense_assessment": "d",
        "evidence_considered": ["E001"], "reasoning": "r",
        "unresolved_questions": [], "limitations": [],
    }


async def test_duplicate_verdict_persistence_updates_single_row(isolated_db, make_trial, get_trial):
    trial_id = await make_trial("running")

    async with isolated_db() as db:
        await save_verdict(db, trial_id, _verdict("not_proven"))
    async with isolated_db() as db:
        await save_verdict(db, trial_id, _verdict("guilty"))

    async with isolated_db() as db:
        count = await db.scalar(select(func.count(Verdict.id)).where(Verdict.trial_id == trial_id))
        outcome = await db.scalar(select(Verdict.outcome).where(Verdict.trial_id == trial_id))
    trial = await get_trial(trial_id)

    assert count == 1
    assert outcome == "guilty"
    assert trial.status == "completed" and trial.completed_at is not None


async def test_verdict_failure_rolls_back_everything(isolated_db, make_trial, get_trial):
    trial_id = await make_trial("running")
    incomplete = _verdict()
    del incomplete["reasoning"]  # KeyError while staging

    async with isolated_db() as db:
        with pytest.raises(KeyError):
            await save_verdict(db, trial_id, incomplete)

    async with isolated_db() as db:
        count = await db.scalar(select(func.count(Verdict.id)).where(Verdict.trial_id == trial_id))
    assert count == 0
    assert (await get_trial(trial_id)).status == "running"  # not half-completed


async def test_concurrent_event_publishing_keeps_unique_sequences(isolated_db, make_trial):
    from app.services.trial_event_service import publish_trial_event

    trial_id = await make_trial("running")
    await asyncio.gather(*(
        publish_trial_event(trial_id, "trial_update", {"n": i}) for i in range(8)
    ))

    async with isolated_db() as db:
        sequences = (await db.execute(
            select(TrialEvent.sequence).where(TrialEvent.trial_id == trial_id)
        )).scalars().all()
    assert sorted(sequences) == list(range(1, 9))
