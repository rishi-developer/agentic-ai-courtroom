"""Audit fixes: error-message leakage, idempotency cleanup on deletion and
refusal of trials whose (reused) ID already has a checkpoint.

All requests go through the real FastAPI app against temporary databases
(see conftest.isolated_db); no LLM is called.
"""
import sqlite3

import pydantic
import pytest
from langchain_core.exceptions import OutputParserException
from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from typing_extensions import TypedDict

from app.api import trial_routes
from app.graph import checkpointer as checkpointer_module
from app.graph.checkpointer import get_checkpointer, thread_has_checkpoint
from app.models import IdempotencyKey, Trial
from app.services import trial_execution_service as execution
from app.services import trial_interaction_service

pytestmark = pytest.mark.asyncio(loop_scope="session")

PRIVATE = "PRIVATE MODEL OUTPUT"


def _assert_generic_500(response):
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error"
    assert body["detail"] == "An unexpected error occurred."
    assert body["error"]["request_id"] == response.headers["x-request-id"]
    assert PRIVATE not in response.text
    assert "validation error" not in response.text.lower()


class _Model(pydantic.BaseModel):
    decision: str


def _pydantic_error():
    try:
        _Model(decision={"raw": PRIVATE})
    except pydantic.ValidationError as exc:
        return exc


INTERNAL_VALUE_ERRORS = {
    "pydantic_validation": _pydantic_error,
    "output_parser": lambda: OutputParserException(f"Could not parse: {PRIVATE}"),
    "plain_value_error": lambda: ValueError(f"Unknown judge decision: {PRIVATE}"),
}


@pytest.fixture
def failing_graph(monkeypatch):
    """Make the courtroom graph raise the given exception when run."""
    def _use(exc):
        class Graph:
            runs = 0

            async def astream(self, *args, **kwargs):
                Graph.runs += 1
                raise exc
                yield  # pragma: no cover

        async def fake_checkpointer():
            yield None

        monkeypatch.setattr(execution, "compile_courtroom_graph", lambda checkpointer=None: Graph())
        monkeypatch.setattr(execution, "get_checkpointer", fake_checkpointer)
        return Graph
    return _use


@pytest.fixture
def scheduled(monkeypatch):
    calls = []

    async def fake_execute(case_id, trial_id):
        calls.append(trial_id)

    monkeypatch.setattr(trial_routes, "execute_trial", fake_execute)
    return calls


# ---------------------------------------------------------------------------
# Fix 1 – internal errors are not returned to the client
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("kind", list(INTERNAL_VALUE_ERRORS))
async def test_resume_does_not_leak_internal_value_errors(client, make_trial, get_trial, failing_graph, kind, caplog):
    trial_id = await make_trial("waiting_for_user")
    failing_graph(INTERNAL_VALUE_ERRORS[kind]())

    response = await client.post(f"/api/trials/{trial_id}/resume", json={"action": "continue"})

    _assert_generic_500(response)
    assert (await get_trial(trial_id)).status == "failed"  # failure still recorded
    # Full detail stays in the server log.
    assert any(PRIVATE in r.getMessage() or (r.exc_info and PRIVATE in str(r.exc_info[1]))
               for r in caplog.records)


@pytest.mark.parametrize("kind", list(INTERNAL_VALUE_ERRORS))
async def test_questions_does_not_leak_internal_value_errors(client, make_trial, get_trial, failing_graph, kind):
    trial_id = await make_trial("waiting_for_user")
    failing_graph(INTERNAL_VALUE_ERRORS[kind]())

    response = await client.post(
        f"/api/trials/{trial_id}/questions", json={"question": "Was the footage verified?"}
    )

    _assert_generic_500(response)
    assert (await get_trial(trial_id)).status == "failed"


@pytest.mark.parametrize("kind", list(INTERNAL_VALUE_ERRORS))
async def test_evidence_does_not_leak_internal_value_errors(client, make_trial, monkeypatch, kind):
    trial_id = await make_trial("running")

    class BrokenTool:
        async def ainvoke(self, *args, **kwargs):
            raise INTERNAL_VALUE_ERRORS[kind]()

    monkeypatch.setattr(trial_interaction_service, "submit_new_evidence", BrokenTool())

    response = await client.post(f"/api/trials/{trial_id}/evidence", json={
        "title": "Receipt", "description": "A receipt", "evidence_type": "document",
        "content": "Receipt content",
    })

    _assert_generic_500(response)


EVIDENCE = {"title": "Receipt", "description": "A receipt", "evidence_type": "document",
            "content": "Receipt content"}


@pytest.mark.parametrize("method,path,status,payload,expected_code,expected_detail", [
    ("post", "/api/trials/{missing}/resume", None, {"action": "continue"}, 400, "Trial not found"),
    ("post", "/api/trials/{id}/resume", "running", {"action": "continue"}, 400,
     "Trial is not waiting for user interaction"),
    ("post", "/api/trials/{id}/resume", "waiting_for_user", {"action": "dance"}, 400,
     "Unsupported user action"),
    ("post", "/api/trials/{missing}/questions", None, {"question": "Is this fair?"}, 404,
     "Trial not found"),
    ("post", "/api/trials/{id}/questions", "completed", {"question": "Is this fair?"}, 400,
     "Trial is not waiting for user interaction"),
    ("post", "/api/trials/{missing}/evidence", None, EVIDENCE, 400, "Trial not found"),
    ("post", "/api/trials/{id}/evidence", "waiting_for_user", EVIDENCE, 400,
     "Evidence can only be submitted to a running trial"),
])
async def test_legitimate_client_errors_are_unchanged(
    client, make_trial, failing_graph, method, path, status, payload, expected_code, expected_detail
):
    graph = failing_graph(RuntimeError("must not run"))
    trial_id = await make_trial(status) if status else None
    url = path.format(id=trial_id, missing=999_999)

    response = await getattr(client, method)(url, json=payload)

    assert response.status_code == expected_code
    assert response.json()["detail"] == expected_detail
    assert graph.runs == 0


async def test_rejected_resume_does_not_fail_running_trial(client, make_trial, get_trial, failing_graph):
    trial_id = await make_trial("running")
    failing_graph(RuntimeError("must not run"))

    response = await client.post(f"/api/trials/{trial_id}/resume", json={"action": "continue"})

    assert response.status_code == 400
    assert (await get_trial(trial_id)).status == "running"


# ---------------------------------------------------------------------------
# Fix 2 – idempotency records are deleted with their trial
# ---------------------------------------------------------------------------
async def _create(client, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return await client.post("/api/trials/", json={"case_id": 1}, headers=headers)


async def _set_status(session_factory, trial_id, status):
    async with session_factory() as db:
        await db.execute(update(Trial).where(Trial.id == trial_id).values(status=status))
        await db.commit()


async def _key_count(session_factory, **filters):
    async with session_factory() as db:
        query = select(func.count(IdempotencyKey.id))
        for name, value in filters.items():
            query = query.where(getattr(IdempotencyKey, name) == value)
        return await db.scalar(query)


async def test_idempotency_records_are_deleted_with_their_trial(client, isolated_db, scheduled):
    trial_id = (await _create(client, "key-delete")).json()["id"]
    await _set_status(isolated_db, trial_id, "completed")
    assert await _key_count(isolated_db, resource_id=trial_id) == 1

    response = await client.delete(f"/api/trials/{trial_id}")

    assert response.status_code == 200
    assert await _key_count(isolated_db, resource_id=trial_id) == 0


async def test_deleting_one_trial_keeps_other_trials_keys(client, isolated_db, scheduled):
    first = (await _create(client, "key-first")).json()["id"]
    second = (await _create(client, "key-second")).json()["id"]
    await _set_status(isolated_db, first, "completed")

    await client.delete(f"/api/trials/{first}")

    assert await _key_count(isolated_db, key="key-first") == 0
    assert await _key_count(isolated_db, key="key-second", resource_id=second) == 1
    replay = await _create(client, "key-second")
    assert replay.json()["id"] == second
    assert replay.headers["idempotent-replayed"] == "true"


async def test_failed_delete_rolls_back_idempotency_cleanup(client, isolated_db, scheduled, monkeypatch):
    trial_id = (await _create(client, "key-rollback")).json()["id"]
    await _set_status(isolated_db, trial_id, "completed")
    real_execute = AsyncSession.execute

    async def failing_execute(self, statement, *args, **kwargs):
        if "DELETE FROM trials" in str(statement):
            raise OperationalError("DELETE", {}, sqlite3.OperationalError("disk I/O failure"))
        return await real_execute(self, statement, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "execute", failing_execute)
        response = await client.delete(f"/api/trials/{trial_id}")

    assert response.status_code == 500
    async with isolated_db() as db:
        assert await db.get(Trial, trial_id) is not None
    assert await _key_count(isolated_db, key="key-rollback", resource_id=trial_id) == 1


async def test_old_key_cannot_return_trial_that_reused_the_id(client, isolated_db, scheduled):
    original = (await _create(client, "key-reuse")).json()["id"]
    await _set_status(isolated_db, original, "completed")
    assert (await client.delete(f"/api/trials/{original}")).status_code == 200

    # SQLite reuses the deleted (highest) ID for the next trial.
    unrelated = (await _create(client)).json()["id"]
    assert unrelated == original

    replay = await _create(client, "key-reuse")

    assert replay.status_code == 201
    assert replay.json()["id"] != unrelated
    assert "idempotent-replayed" not in replay.headers


# ---------------------------------------------------------------------------
# Fix 3 – no new trial on top of an existing checkpoint
# ---------------------------------------------------------------------------
class _S(TypedDict):
    n: int


async def _write_checkpoint(thread_id: str):
    builder = StateGraph(_S)
    builder.add_node("step", lambda state: {"n": state["n"] + 1})
    builder.add_edge(START, "step")
    builder.add_edge("step", END)
    async for saver in get_checkpointer():
        await builder.compile(checkpointer=saver).ainvoke(
            {"n": 0}, {"configurable": {"thread_id": thread_id}}
        )
        break


def _checkpoint_rows(thread_id: str):
    connection = sqlite3.connect(checkpointer_module.CHECKPOINT_DATABASE)
    try:
        return (
            connection.execute(
                "SELECT * FROM checkpoints WHERE thread_id = ? ORDER BY checkpoint_id", (thread_id,)
            ).fetchall(),
            connection.execute(
                "SELECT * FROM writes WHERE thread_id = ? ORDER BY checkpoint_id, task_id, idx", (thread_id,)
            ).fetchall(),
        )
    finally:
        connection.close()


async def _trial_count(session_factory):
    async with session_factory() as db:
        return await db.scalar(select(func.count(Trial.id)))


async def _leave_checkpoint_for_next_id(client, isolated_db, scheduled, monkeypatch) -> int:
    """Delete the newest trial while its checkpoint cleanup fails."""
    trial_id = (await _create(client)).json()["id"]
    await _write_checkpoint(str(trial_id))
    await _set_status(isolated_db, trial_id, "completed")

    async def broken_checkpointer():
        raise sqlite3.OperationalError("checkpoint database unavailable")
        yield  # pragma: no cover

    with monkeypatch.context() as patch:
        patch.setattr(trial_routes, "get_checkpointer", broken_checkpointer)
        response = await client.delete(f"/api/trials/{trial_id}")
    assert response.json()["checkpoint_cleanup"] == "failed"

    scheduled.clear()
    return trial_id


async def test_creation_works_when_no_checkpoint_exists(client, isolated_db, scheduled):
    response = await _create(client)

    assert response.status_code == 201
    trial_id = response.json()["id"]
    assert scheduled == [trial_id]
    assert not await thread_has_checkpoint(str(trial_id))


@pytest.mark.parametrize("key", [None, "key-conflict"])
async def test_creation_is_refused_when_reused_id_has_checkpoint(client, isolated_db, scheduled, monkeypatch, key):
    leftover = await _leave_checkpoint_for_next_id(client, isolated_db, scheduled, monkeypatch)
    before = _checkpoint_rows(str(leftover))
    trials_before = await _trial_count(isolated_db)
    assert before[0], "precondition: the leftover checkpoint exists"

    response = await _create(client, key)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "checkpoint_conflict"
    assert scheduled == []  # execution never scheduled
    assert await _trial_count(isolated_db) == trials_before  # nothing persisted
    assert await _key_count(isolated_db) == 0
    assert _checkpoint_rows(str(leftover)) == before  # checkpoint untouched

    # Refused consistently until an operator resolves it.
    assert (await _create(client)).status_code == 409


async def test_inspection_failure_refuses_creation(client, isolated_db, scheduled, monkeypatch, tmp_path):
    trials_before = await _trial_count(isolated_db)

    # A real failure: SQLite cannot open a directory as a database.
    with monkeypatch.context() as patch:
        patch.setattr(checkpointer_module, "CHECKPOINT_DATABASE", str(tmp_path))
        response = await _create(client, "key-unavailable")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "checkpoint_store_unavailable"
    assert scheduled == []
    assert await _trial_count(isolated_db) == trials_before
    assert await _key_count(isolated_db, key="key-unavailable") == 0


async def test_thread_has_checkpoint_matches_saved_state(isolated_db):
    assert not await thread_has_checkpoint("no-such-thread")
    await _write_checkpoint("thread-x")
    assert await thread_has_checkpoint("thread-x")
