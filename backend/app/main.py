import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config.settings import settings
from app.core.logging_config import setup_logging

setup_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)

from app.core.errors import register_exception_handlers
from app.core.metrics import metrics
from app.core.middleware import RequestContextMiddleware
from app.database.connection import create_tables
from app.database.maintenance import (
    reconcile_orphaned_checkpoints,
    reconcile_orphaned_trials,
)
from app.models import Case
from app.api.case_routes import router as case_router

from app.api.trial_routes import router as trial_router
from app.api.trial_event_routes import router as trial_event_router
from app.api.ops_routes import router as ops_router

from fastapi.middleware.cors import CORSMiddleware

logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        "Starting %s (env=%s, model=%s, llm_max_concurrency=%s, openai_max_retries=%s)",
        settings.APP_NAME, settings.APP_ENV, settings.OPENAI_MODEL,
        settings.LLM_MAX_CONCURRENCY, settings.OPENAI_MAX_RETRIES,
    )
    await create_tables()

    # Report (and optionally repair) state left by a previous process.
    # Failures here are logged but must not prevent the API from starting.
    try:
        await reconcile_orphaned_trials(
            mark_failed=settings.MARK_ORPHANED_TRIALS_FAILED_ON_STARTUP
        )
        await reconcile_orphaned_checkpoints(
            delete=settings.CLEANUP_ORPHANED_CHECKPOINTS_ON_STARTUP
        )
    except Exception:
        logger.exception("Startup reconciliation failed")

    yield

    active = metrics.active_executions()
    if active:
        # In-process executions do not survive the process. A cancelled task
        # records its trial as failed (execution_interrupted); if the process
        # is killed instead, the trial is reported at the next startup.
        logger.warning(
            "Shutting down with %s trial execution(s) in progress; they will "
            "not survive the process exit: %s",
            len(active), ", ".join(f"{t}:{k}" for t, k in active.items()),
        )
    logger.info("Shutting down %s", settings.APP_NAME)


app = FastAPI(
    title=settings.APP_NAME,
    description="An Agentic AI-powered courtroom simulation",
    version="1.0.0",
    # Not tied to settings.DEBUG: FastAPI's debug mode returns stack traces
    # to clients. Tracebacks are written to the server log instead.
    debug=False,
    lifespan=lifespan
)

register_exception_handlers(app)

app.add_middleware(
    RequestContextMiddleware,
    max_body_bytes=settings.MAX_REQUEST_BODY_BYTES,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Idempotent-Replayed"],
)

app.include_router(case_router)
app.include_router(trial_router)
app.include_router(trial_event_router)
app.include_router(ops_router)

@app.get("/")
async def home():
    return {
        "message": f"Welcome to {settings.APP_NAME}"
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy"}
