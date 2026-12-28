
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import TrialRequestError
from app.models.trial import Trial
from app.tools.evidence_submission_tools import submit_new_evidence
from app.services.trial_event_service import publish_trial_event

from app.services.trial_execution_service import resume_trial

async def submit_trial_evidence(
    db: AsyncSession,
    trial_id: int,
    evidence_data: dict
):
    trial = await db.get(Trial, trial_id)

    if not trial:
        raise TrialRequestError("Trial not found")

    if trial.status != "running":
        raise TrialRequestError("Evidence can only be submitted to a running trial")

    result = await submit_new_evidence.ainvoke({
        "case_id": trial.case_id,
        **evidence_data
    })

    return result



async def ask_judge(trial_id: int, question: str):
    await resume_trial(
        trial_id=trial_id,
        user_response={
            "action": "ask_judge",
            "question": question
        }
    )

    return {
        "success": True,
        "message": "Question submitted to the judge successfully."
    }
