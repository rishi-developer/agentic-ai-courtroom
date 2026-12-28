"""Operational endpoints: readiness and metrics."""
import logging
import secrets

from fastapi import APIRouter, Header, HTTPException
from sqlalchemy import text

from app.config.settings import settings
from app.core.metrics import metrics
from app.database import connection
from app.graph import checkpointer as checkpointer_module

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Operations"])


@router.get("/health/ready")
async def readiness():
    """Checks that both databases can be reached (``/health`` is liveness)."""
    checks = {}

    try:
        async with connection.AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        logger.exception("Readiness check: application database unavailable")
        checks["database"] = "unavailable"

    try:
        async for saver in checkpointer_module.get_checkpointer():
            async with saver.conn.execute("SELECT 1"):
                pass
            break
        checks["checkpoints"] = "ok"
    except Exception:
        logger.exception("Readiness check: checkpoint database unavailable")
        checks["checkpoints"] = "unavailable"

    ready = all(value == "ok" for value in checks.values())

    if not ready:
        raise HTTPException(status_code=503, detail={"status": "not_ready", "checks": checks})

    return {"status": "ready", "checks": checks}


@router.get("/api/metrics")
async def get_metrics(
    x_metrics_key: str | None = Header(default=None, alias="X-Metrics-Key")
):
    """In-process metrics, including LLM token usage and cost estimates.

    The API has no user authentication, so this endpoint is disabled unless
    METRICS_API_KEY is configured, and then requires that key.
    """
    configured = settings.METRICS_API_KEY

    if configured is None or not configured.get_secret_value():
        raise HTTPException(status_code=404, detail="Not Found")

    if not x_metrics_key or not secrets.compare_digest(
        x_metrics_key.encode(), configured.get_secret_value().encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid metrics key")

    return metrics.snapshot()
