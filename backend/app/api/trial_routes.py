from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.connection import get_db
from app.schemas.trial import TrialCreate, TrialResponse
from app.services.trial_service import create_trial
from fastapi import BackgroundTasks
from app.services.trial_execution_service import execute_trial

from app.models.trial import Trial
from app.schemas.verdict import VerdictResponse
from app.services.verdict_service import get_verdict_by_trial_id

from app.schemas.trial_interaction import (
    JudgeQuestionRequest,
    TrialEvidenceRequest
)
from app.services.trial_interaction_service import (
    submit_trial_evidence,
    ask_judge
)

from app.schemas.trial_interaction import TrialResumeRequest
from app.services.trial_execution_service import resume_trial


router = APIRouter(
    prefix="/api/trials",
    tags=["Trials"]
)


@router.post("/", response_model=TrialResponse, status_code=201)
async def start_trial(
    trial_data: TrialCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    try:
        trial = await create_trial(
            db=db,
            case_id=trial_data.case_id
        )

        background_tasks.add_task(
            execute_trial,
            case_id=trial.case_id,
            trial_id=trial.id
        )

        return trial

    except ValueError as error:
        raise HTTPException(
            status_code=404,
            detail=str(error)
        )


@router.get("/{trial_id}", response_model=TrialResponse)
async def get_trial_details(
    trial_id: int,
    db: AsyncSession = Depends(get_db)
):
    trial = await db.get(Trial, trial_id)

    if not trial:
        raise HTTPException(
            status_code=404,
            detail="Trial not found"
        )

    return trial

@router.get("/{trial_id}/verdict", response_model=VerdictResponse)
async def get_trial_verdict(
    trial_id: int,
    db: AsyncSession = Depends(get_db)
):
    trial = await db.get(Trial, trial_id)

    if not trial:
        raise HTTPException(
            status_code=404,
            detail="Trial not found"
        )

    verdict = await get_verdict_by_trial_id(db, trial_id)

    if not verdict:
        raise HTTPException(
            status_code=404,
            detail="Verdict not available yet"
        )

    return verdict

@router.post("/{trial_id}/evidence")
async def add_trial_evidence(
    trial_id: int,
    evidence_data: TrialEvidenceRequest,
    db: AsyncSession = Depends(get_db)
):
    try:
        result = await submit_trial_evidence(
            db,
            trial_id,
            evidence_data.model_dump()
        )
        return {"result": result}

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))




@router.post("/{trial_id}/questions")
async def ask_judge_endpoint(
    trial_id: int,
    request: JudgeQuestionRequest,
    db: AsyncSession = Depends(get_db)
):
    try:
        trial = await db.get(Trial, trial_id)

        if not trial:
            raise HTTPException(
                status_code=404,
                detail="Trial not found"
            )

        if trial.status != "waiting_for_user":
            raise HTTPException(
                status_code=400,
                detail="Trial is not waiting for user interaction"
            )

        result = await ask_judge(
            trial_id=trial_id,
            question=request.question
        )

        return result

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/{trial_id}/resume")
async def resume_trial_endpoint(
    trial_id: int,
    request: TrialResumeRequest
):
    if request.action != "continue":
        raise HTTPException(
            status_code=400,
            detail="Unsupported user action"
        )

    try:
        await resume_trial(
            trial_id=trial_id,
            user_response={
                "action": request.action
            }
        )

        return {
            "success": True,
            "message": "Trial resumed successfully"
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )
