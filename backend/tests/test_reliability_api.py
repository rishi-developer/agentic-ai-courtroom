"""13.1 / 13.5 / 13.6 / 13.7 / 13.8 – API error handling, idempotency,
deletion with checkpoint cleanup, observability and information exposure.

All requests go through the real FastAPI app against temporary databases.
"""
import asyncio
import logging
import sqlite3

import openai
import httpx2
import pytest
from fastapi import APIRouter
from langgraph.graph import END, START, StateGraph
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from typing_extensions import TypedDict

import app.main
from app.api import trial_routes
from app.core.logging_config import ContextFilter, RedactingFormatter, redact
from app.core.metrics import metrics
from app.database.connection import get_db
from app.database.maintenance import (
    find_orphaned_checkpoint_threads,
    reconcile_orphaned_checkpoints,
    reconcile_orphaned_trials,
)
from app.graph.checkpointer import get_checkpointer
from app.models import Trial, TrialEvent, Verdict

pytestmark = pytest.mark.asyncio(loop_scope="session")

SECRET = "sk-proj-THISISASECRETKEY1234567890"

# --- test-only routes that raise specific errors ----------------------------
_probe = APIRouter(prefix="/__probe")


@_probe.get("/unexpected")
async def _unexpected():
    raise RuntimeError(f"internal failure with {SECRET} and /path/to/file.py")


@_probe.get("/db-locked")
async def _db_locked():
    raise OperationalError("UPDATE trials", {}, sqlite3.OperationalError("database is locked"))


@_probe.get("/db-other")
async def _db_other():
    raise OperationalError("SELECT secret_column", {}, sqlite3.OperationalError("no such column"))


@_probe.get("/llm-rate-limit")
async def _llm_rate_limit():
    response = httpx2.Response(
        429, headers={"retry-after": "7"},
        request=httpx2.Request("POST", "https://api.openai.com/v1/chat/completions"),
    )
    raise openai.RateLimitError("Rate limit reached", response=response, body=None)


@_probe.get("/llm-auth")
async def _llm_auth():
    response = httpx2.Response(
        401, request=httpx2.Request("POST", "https://api.openai.com/v1/chat/completions"),
    )
    raise openai.AuthenticationError(f"Incorrect API key provided: {SECRET}", response=response, body=None)


app.main.app.include_router(_probe)


def _assert_error_shape(body, code):
    assert "detail" in body  # backward compatible with existing clients
    assert body["error"]["code"] == code
    assert body["error"]["request_id"]


# --- 13.1 exception handling ---------------------------------------------------
async def test_validation_error_keeps_fastapi_detail(client):
    response = await client.post("/api/trials/", json={"case_id": 0})
    assert response.status_code == 422
    body = response.json()
    _assert_error_shape(body, "validation_error")
    assert isinstance(body["detail"], list) and body["detail"][0]["loc"] == ["body", "case_id"]


async def test_http_exception_keeps_detail_string(client):
    response = await client.get("/api/trials/999999")
    assert response.status_code == 404
    body = response.json()
    assert body["detail"] == "Trial not found"
    _assert_error_shape(body, "not_found")


async def test_unexpected_error_is_generic_500_without_internals(client, caplog):
    with caplog.at_level(logging.ERROR):
        response = await client.get("/__probe/unexpected")

    assert response.status_code == 500
    body = response.json()
    _assert_error_shape(body, "internal_error")
    assert "sk-" not in response.text and "Traceback" not in response.text
    assert ".py" not in response.text
    assert response.headers["x-request-id"] == body["error"]["request_id"]
    # Full detail is logged server-side.
    assert any(r.exc_info for r in caplog.records)


async def test_database_lock_maps_to_503(client):
    response = await client.get("/__probe/db-locked")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
    _assert_error_shape(response.json(), "database_busy")


async def test_other_database_errors_do_not_leak_sql(client):
    response = await client.get("/__probe/db-other")
    assert response.status_code == 500
    _assert_error_shape(response.json(), "database_error")
    assert "secret_column" not in response.text


async def test_llm_rate_limit_maps_to_503_with_provider_retry_after(client):
    response = await client.get("/__probe/llm-rate-limit")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "7"
    _assert_error_shape(response.json(), "llm_rate_limited")


async def test_llm_auth_error_does_not_expose_key(client):
    response = await client.get("/__probe/llm-auth")
    assert response.status_code == 502
    _assert_error_shape(response.json(), "llm_provider_configuration_error")
    assert "sk-" not in response.text


async def test_database_failure_on_real_endpoint(client):
    async def broken_db():
        class Broken:
            async def execute(self, *a, **k):
                raise OperationalError("SELECT", {}, sqlite3.OperationalError("database is locked"))

            async def rollback(self):
                pass
        yield Broken()

    app.main.app.dependency_overrides[get_db] = broken_db
    try:
        response = await client.get("/api/trials/?page=1")
    finally:
        app.main.app.dependency_overrides.clear()

    assert response.status_code == 503
    _assert_error_shape(response.json(), "database_busy")


# --- 13.7 request correlation -------------------------------------------------
async def test_request_id_is_propagated_or_generated(client):
    supplied = await client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert supplied.headers["x-request-id"] == "abc-123"

    invalid = await client.get("/health", headers={"X-Request-ID": "bad id <script>"})
    assert invalid.headers["x-request-id"] != "bad id <script>"
    assert len(invalid.headers["x-request-id"]) == 32


async def test_oversized_body_is_rejected(client, monkeypatch):
    middleware_app = app.main.app.middleware_stack
    # Find the RequestContextMiddleware instance in the built stack.
    from app.core.middleware import RequestContextMiddleware
    node = middleware_app
    while node is not None and not isinstance(node, RequestContextMiddleware):
        node = getattr(node, "app", None)
    monkeypatch.setattr(node, "max_body_bytes", 50)

    response = await client.post("/api/trials/", content=b'{"case_id": 1, "x": "' + b"a" * 100 + b'"}',
                                 headers={"content-type": "application/json"})
    assert response.status_code == 413
    _assert_error_shape(response.json(), "payload_too_large")


# --- 13.6 idempotent trial creation -------------------------------------------
@pytest.fixture
def scheduled(monkeypatch):
    calls = []

    async def fake_execute(case_id, trial_id):
        calls.append(trial_id)

    monkeypatch.setattr(trial_routes, "execute_trial", fake_execute)
    return calls


async def _trial_count(session_factory):
    async with session_factory() as db:
        return await db.scalar(select(func.count(Trial.id)))


async def test_create_without_key_is_unchanged(client, isolated_db, scheduled):
    first = await client.post("/api/trials/", json={"case_id": 1})
    second = await client.post("/api/trials/", json={"case_id": 1})

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert set(first.json()) == {"id", "case_id", "status", "created_at"}
    assert len(scheduled) == 2


async def test_duplicate_creation_with_same_key_is_replayed(client, isolated_db, scheduled):
    headers = {"Idempotency-Key": "create-123"}
    first = await client.post("/api/trials/", json={"case_id": 1}, headers=headers)
    second = await client.post("/api/trials/", json={"case_id": 1}, headers=headers)

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert second.headers["idempotent-replayed"] == "true"
    assert await _trial_count(isolated_db) == 1
    assert scheduled == [first.json()["id"]]  # executed once


async def test_concurrent_creation_with_same_key_creates_one_trial(client, isolated_db, scheduled):
    headers = {"Idempotency-Key": "race-1"}
    responses = await asyncio.gather(*(
        client.post("/api/trials/", json={"case_id": 1}, headers=headers) for _ in range(5)
    ))

    assert {r.status_code for r in responses} == {201}
    assert len({r.json()["id"] for r in responses}) == 1
    assert await _trial_count(isolated_db) == 1
    assert len(scheduled) == 1


async def test_key_reused_with_different_request_is_rejected(client, isolated_db, scheduled):
    headers = {"Idempotency-Key": "reuse-1"}
    await client.post("/api/trials/", json={"case_id": 1}, headers=headers)
    conflict = await client.post("/api/trials/", json={"case_id": 2}, headers=headers)

    assert conflict.status_code == 409
    _assert_error_shape(conflict.json(), "conflict")


async def test_create_for_missing_case_keeps_404(client, scheduled):
    response = await client.post("/api/trials/", json={"case_id": 999}, headers={"Idempotency-Key": "k"})
    assert response.status_code == 404
    assert scheduled == []


# --- 13.5 deletion across two databases ----------------------------------------
class _S(TypedDict):
    n: int


async def _write_checkpoint(thread_id: str):
    builder = StateGraph(_S)
    builder.add_node("step", lambda state: {"n": state["n"] + 1})
    builder.add_edge(START, "step")
    builder.add_edge("step", END)
    async for saver in get_checkpointer():
        graph = builder.compile(checkpointer=saver)
        await graph.ainvoke({"n": 0}, {"configurable": {"thread_id": thread_id}})
        break


async def _has_checkpoint(thread_id: str) -> bool:
    async for saver in get_checkpointer():
        found = await saver.aget_tuple({"configurable": {"thread_id": thread_id}})
        return found is not None


async def _seed_completed_trial(isolated_db, make_trial):
    from app.services.trial_event_service import publish_trial_event
    from app.services.verdict_service import save_verdict

    trial_id = await make_trial("running")
    async with isolated_db() as db:
        await save_verdict(db, trial_id, {
            "outcome": "not_proven", "accused": "Alex", "prosecution_assessment": "p",
            "defense_assessment": "d", "evidence_considered": [], "reasoning": "r",
            "unresolved_questions": [], "limitations": [],
        })
    await publish_trial_event(trial_id, "trial_completed", {"stage": "trial_completed"})
    await _write_checkpoint(str(trial_id))
    return trial_id


async def test_delete_removes_records_then_checkpoints(client, isolated_db, make_trial):
    trial_id = await _seed_completed_trial(isolated_db, make_trial)
    assert await _has_checkpoint(str(trial_id))

    response = await client.delete(f"/api/trials/{trial_id}")

    assert response.status_code == 200
    assert response.json()["checkpoint_cleanup"] == "completed"
    assert response.json()["success"] is True
    async with isolated_db() as db:
        assert await db.get(Trial, trial_id) is None
        assert await db.scalar(select(func.count(Verdict.id)).where(Verdict.trial_id == trial_id)) == 0
        assert await db.scalar(select(func.count(TrialEvent.id)).where(TrialEvent.trial_id == trial_id)) == 0
    assert not await _has_checkpoint(str(trial_id))


async def test_failed_checkpoint_cleanup_is_reported_and_recoverable(client, isolated_db, make_trial, monkeypatch):
    trial_id = await _seed_completed_trial(isolated_db, make_trial)

    async def broken_checkpointer():
        raise sqlite3.OperationalError("checkpoint database unavailable")
        yield  # pragma: no cover

    # Scoped patch: monkeypatch.undo() would also revert the DB isolation.
    with monkeypatch.context() as patch:
        patch.setattr(trial_routes, "get_checkpointer", broken_checkpointer)
        response = await client.delete(f"/api/trials/{trial_id}")

    # The trial is deleted (committed first); the failure is not hidden.
    assert response.status_code == 200
    assert response.json()["checkpoint_cleanup"] == "failed"
    assert metrics.counter("checkpoint_cleanup_failures") == 1

    # Recovery: the leftover checkpoint is detected and can be removed.
    assert str(trial_id) in await find_orphaned_checkpoint_threads()
    await reconcile_orphaned_checkpoints(delete=True)
    assert not await _has_checkpoint(str(trial_id))


async def test_failed_delete_rolls_back_all_records(client, isolated_db, make_trial, monkeypatch):
    trial_id = await _seed_completed_trial(isolated_db, make_trial)

    real_execute = None

    async def failing_execute(self, statement, *args, **kwargs):
        if "DELETE FROM trials" in str(statement):
            raise OperationalError("DELETE", {}, sqlite3.OperationalError("disk full"))
        return await real_execute(self, statement, *args, **kwargs)

    from sqlalchemy.ext.asyncio import AsyncSession
    real_execute = AsyncSession.execute
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "execute", failing_execute)
        response = await client.delete(f"/api/trials/{trial_id}")

    assert response.status_code == 500
    assert response.json()["detail"] == "Failed to delete trial"
    async with isolated_db() as db:  # nothing partially deleted
        assert await db.get(Trial, trial_id) is not None
        assert await db.scalar(select(func.count(Verdict.id)).where(Verdict.trial_id == trial_id)) == 1
        assert await db.scalar(select(func.count(TrialEvent.id)).where(TrialEvent.trial_id == trial_id)) == 1
    assert await _has_checkpoint(str(trial_id))


@pytest.mark.parametrize("status", ["pending", "running", "in_progress"])
async def test_executing_trials_cannot_be_deleted(client, make_trial, status):
    trial_id = await make_trial(status)
    response = await client.delete(f"/api/trials/{trial_id}")
    assert response.status_code == 409
    assert response.json()["detail"] == "Cannot delete a pending or running trial"


# --- startup reconciliation -----------------------------------------------------
async def test_orphaned_trials_reported_and_optionally_failed(isolated_db, make_trial, get_trial):
    running = await make_trial("in_progress")
    waiting = await make_trial("waiting_for_user")

    assert running in await reconcile_orphaned_trials(mark_failed=False)
    assert (await get_trial(running)).status == "in_progress"  # report only by default

    await reconcile_orphaned_trials(mark_failed=True)
    assert (await get_trial(running)).status == "failed"
    assert (await get_trial(waiting)).status == "waiting_for_user"  # resumable, untouched


# --- 13.7 / 13.8 metrics endpoint -------------------------------------------
async def test_metrics_disabled_without_key(client, monkeypatch):
    monkeypatch.setattr(app.main.settings, "METRICS_API_KEY", None)
    assert (await client.get("/api/metrics")).status_code == 404


async def test_metrics_require_valid_key(client, monkeypatch):
    from app.api import ops_routes
    monkeypatch.setattr(ops_routes.settings, "METRICS_API_KEY", SecretStr("ops-key"))

    assert (await client.get("/api/metrics")).status_code == 401
    assert (await client.get("/api/metrics", headers={"X-Metrics-Key": "wrong"})).status_code == 401

    ok = await client.get("/api/metrics", headers={"X-Metrics-Key": "ops-key"})
    assert ok.status_code == 200
    body = ok.json()
    assert {"counters", "timings", "llm", "active_executions"} <= set(body)
    assert body["llm"]["estimated_cost_usd"] is None  # no pricing configured


async def test_readiness_reports_both_databases(client):
    response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok", "checkpoints": "ok"}


# --- 13.8 input validation and log redaction --------------------------------------
@pytest.mark.parametrize("path", [
    "/api/trials/?page=0",
    "/api/trials/?limit=1000",
    "/api/trials/?search=" + "a" * 201,
    "/api/trials/not-a-number",
])
async def test_invalid_parameters_are_rejected(client, path):
    assert (await client.get(path)).status_code == 422


async def test_invalid_payloads_are_rejected(client, make_trial):
    trial_id = await make_trial("waiting_for_user")
    assert (await client.post(f"/api/trials/{trial_id}/resume", json={})).status_code == 422
    assert (await client.post(f"/api/trials/{trial_id}/questions", json={"question": "?"})).status_code == 422
    assert (await client.post("/api/trials/", content=b"not json",
                              headers={"content-type": "application/json"})).status_code == 422


def test_log_redaction_removes_secrets():
    text = redact(f"key {SECRET} Authorization: Bearer abc.def.ghi api_key=xyz123 password: hunter2")
    assert "THISISASECRET" not in text
    assert "abc.def.ghi" not in text
    assert "xyz123" not in text
    assert "hunter2" not in text

    record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed with %s", (SECRET,), None)
    ContextFilter().filter(record)
    formatted = RedactingFormatter("%(message)s [%(request_id)s]").format(record)
    assert "THISISASECRET" not in formatted
