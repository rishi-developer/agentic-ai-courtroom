"""Correlation context shared by logs, metrics and error responses.

Context variables are copied into asyncio tasks, so values set for a
request or a trial execution follow the work into LangGraph nodes and
FastAPI background tasks.
"""
from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
trial_id_var: ContextVar[int | None] = ContextVar("trial_id", default=None)
