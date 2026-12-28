
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.trial import Trial
from app.models.verdict import Verdict
from app.core.metrics import metrics

logger = logging.getLogger(__name__)


async def save_verdict(
    db: AsyncSession,
    trial_id: int,
    verdict_data: dict
):
    try:
        verdict = await _apply_verdict(db, trial_id, verdict_data)
        await db.commit()
    except IntegrityError:
        # uq_verdict_trial: another writer inserted this trial's verdict
        # first. Roll back and update that row instead of duplicating it.
        await db.rollback()
        logger.warning(
            "Verdict for trial %s already existed; updating it", trial_id
        )
        verdict = await _apply_verdict(db, trial_id, verdict_data)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await db.refresh(verdict)

    metrics.inc("verdicts_persisted", outcome=verdict.outcome)
    logger.info("Verdict persisted for trial %s", trial_id)

    return verdict


async def _apply_verdict(db: AsyncSession, trial_id: int, verdict_data: dict):
    """Stage the verdict and the trial completion in the current transaction."""
    # Verify that the trial exists
    trial = await db.get(Trial, trial_id)

    if not trial:
        raise ValueError(f"Trial {trial_id} does not exist")

    # Check whether a verdict already exists
    result = await db.execute(
        select(Verdict).where(Verdict.trial_id == trial_id)
    )

    verdict = result.scalar_one_or_none()

    if verdict is None:
        verdict = Verdict(trial_id=trial_id)
        db.add(verdict)

    # Save or update verdict details
    verdict.outcome = verdict_data["outcome"]
    verdict.accused = verdict_data["accused"]
    verdict.prosecution_assessment = verdict_data["prosecution_assessment"]
    verdict.defense_assessment = verdict_data["defense_assessment"]
    verdict.evidence_considered = json.dumps(
        verdict_data.get("evidence_considered", [])
    )
    verdict.reasoning = verdict_data["reasoning"]
    verdict.unresolved_questions = json.dumps(
        verdict_data.get("unresolved_questions", [])
    )
    verdict.limitations = json.dumps(
        verdict_data.get("limitations", [])
    )

    # Mark trial as completed, in the same transaction as the verdict
    trial.status = "completed"
    if trial.completed_at is None:
        trial.completed_at = datetime.now(timezone.utc)

    return verdict




async def get_verdict_by_trial_id(db: AsyncSession, trial_id: int):
    result = await db.execute(
        select(Verdict).where(Verdict.trial_id == trial_id)
    )

    verdict = result.scalar_one_or_none()

    if not verdict:
        return None

    return {
        "id": verdict.id,
        "trial_id": verdict.trial_id,
        "outcome": verdict.outcome,
        "accused": verdict.accused,
        "prosecution_assessment": verdict.prosecution_assessment,
        "defense_assessment": verdict.defense_assessment,
        "evidence_considered": json.loads(verdict.evidence_considered),
        "reasoning": verdict.reasoning,
        "unresolved_questions": json.loads(verdict.unresolved_questions),
        "limitations": json.loads(verdict.limitations),
        "created_at": verdict.created_at,
    }
