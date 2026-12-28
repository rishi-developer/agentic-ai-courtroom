
import hashlib
import json
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    CheckpointConflictError,
    CheckpointStoreUnavailableError,
    ConflictError,
)
from app.graph import checkpointer as checkpointer_module
from app.core.metrics import metrics
from app.models.case import Case
from app.models.idempotency_key import IdempotencyKey
from app.models.trial import Trial

logger = logging.getLogger(__name__)

TRIAL_CREATE_SCOPE = "POST /api/trials"


async def ensure_no_existing_checkpoint(trial_id: int) -> None:
    """Refuse a new trial whose thread ID already has LangGraph state.

    SQLite can reuse a deleted trial's ID. If that trial's checkpoint cleanup
    failed, the new trial would otherwise start on top of the old trial's
    saved state. The existing checkpoint is never modified or deleted here.
    """
    thread_id = str(trial_id)  # same thread_id format used for execution

    try:
        exists = await checkpointer_module.thread_has_checkpoint(thread_id)
    except Exception as exc:
        # Never treat a failed inspection as "no checkpoint".
        metrics.inc("checkpoint_inspection_failures")
        logger.exception(
            "Could not inspect checkpoints for new trial %s; refusing to create it",
            trial_id,
        )
        raise CheckpointStoreUnavailableError() from exc

    if exists:
        metrics.inc("checkpoint_conflicts")
        logger.error(
            "New trial %s refused: checkpoint thread %s already holds saved "
            "state (likely left by a deleted trial whose checkpoint cleanup "
            "failed). The checkpoint was left untouched.",
            trial_id, thread_id,
        )
        raise CheckpointConflictError()


async def create_trial(db: AsyncSession, case_id: int):

    case = await db.get(Case, case_id)

    if not case:
        raise ValueError(f"Case {case_id} does not exist")

    trial = Trial(
        case_id=case_id,
        status="pending"
    )

    db.add(trial)

    try:
        # The ID is assigned by the flush; the checkpoint check runs before
        # the commit, so a refused trial is never persisted.
        await db.flush()
        await ensure_no_existing_checkpoint(trial.id)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await db.refresh(trial)

    metrics.inc("trials_created")
    logger.info("Trial %s created for case %s", trial.id, case_id)

    return trial


def request_fingerprint(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()


async def _replay(db: AsyncSession, record: IdempotencyKey, request_hash: str):
    if record.request_hash != request_hash:
        raise ConflictError(
            "This Idempotency-Key was already used with a different request."
        )

    trial = await db.get(Trial, record.resource_id)
    if trial is None:
        # The trial created for this key was deleted since.
        raise ConflictError(
            "The trial created with this Idempotency-Key no longer exists."
        )

    metrics.inc("idempotent_replays")
    logger.info("Idempotent replay of trial %s", trial.id)
    return trial


async def _find_key(db: AsyncSession, key: str):
    result = await db.execute(
        select(IdempotencyKey).where(
            IdempotencyKey.scope == TRIAL_CREATE_SCOPE,
            IdempotencyKey.key == key,
        )
    )
    return result.scalar_one_or_none()


async def create_trial_idempotent(
    db: AsyncSession,
    case_id: int,
    idempotency_key: str,
) -> tuple[Trial, bool]:
    """Create a trial at most once per Idempotency-Key.

    Returns (trial, created). ``created`` is False when an earlier request
    with the same key already created the trial.
    """
    request_hash = request_fingerprint({"case_id": case_id})

    existing = await _find_key(db, idempotency_key)
    if existing:
        return await _replay(db, existing, request_hash), False

    case = await db.get(Case, case_id)
    if not case:
        raise ValueError(f"Case {case_id} does not exist")

    trial = Trial(case_id=case_id, status="pending")
    db.add(trial)

    try:
        # Trial and key are committed in one transaction: either both exist
        # or neither does.
        await db.flush()
        await ensure_no_existing_checkpoint(trial.id)
        db.add(IdempotencyKey(
            scope=TRIAL_CREATE_SCOPE,
            key=idempotency_key,
            request_hash=request_hash,
            resource_id=trial.id,
        ))
        await db.commit()
    except IntegrityError:
        # A concurrent request with the same key committed first.
        await db.rollback()
        existing = await _find_key(db, idempotency_key)
        if existing is None:
            raise
        return await _replay(db, existing, request_hash), False
    except Exception:
        # e.g. checkpoint conflict: neither the trial nor the key is kept.
        await db.rollback()
        raise

    await db.refresh(trial)

    metrics.inc("trials_created")
    logger.info("Trial %s created for case %s (idempotent request)", trial.id, case_id)

    return trial, True
