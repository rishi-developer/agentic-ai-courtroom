import inspect

def find_coroutines(data, path="response"):
    if inspect.isawaitable(data):
        print(f"UNAWAITED COROUTINE FOUND: {path}")
        return

    if isinstance(data, dict):
        for key, value in data.items():
            find_coroutines(value, f"{path}.{key}")

    elif isinstance(data, (list, tuple)):
        for index, value in enumerate(data):
            find_coroutines(value, f"{path}[{index}]")


import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.connection import get_db
from app.schemas.trial import TrialCreate, TrialResponse
from app.services.trial_service import (
    TRIAL_CREATE_SCOPE,
    create_trial,
    create_trial_idempotent
)
from app.models.idempotency_key import IdempotencyKey
from app.services.trial_status_service import EXECUTING_STATUSES
from app.core.metrics import metrics
from app.core.errors import TrialRequestError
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


from fastapi import Query
from sqlalchemy import select, func
from app.models.case import Case
from app.models.verdict import Verdict
from app.schemas.trial import TrialHistoryItem, TrialHistoryResponse



import json

from app.models.evidence import Evidence
from app.models.witness import Witness
from app.models.trial_argument import TrialArgument
from app.models.witness_testimony import WitnessTestimony

from app.graph.checkpointer import get_checkpointer
from app.graph.courtroom_graph import compile_courtroom_graph
from sqlalchemy import delete
from app.models.trial_event import TrialEvent

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/trials",
    tags=["Trials"]
)


@router.post("/", response_model=TrialResponse, status_code=201)
async def start_trial(
    trial_data: TrialCreate,
    background_tasks: BackgroundTasks,
    response: Response,
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        min_length=1,
        max_length=255
    )
):
    try:
        if idempotency_key:
            # Optional: a retried request with the same key returns the
            # trial created the first time instead of starting another one.
            trial, created = await create_trial_idempotent(
                db=db,
                case_id=trial_data.case_id,
                idempotency_key=idempotency_key
            )

            if not created:
                response.headers["Idempotent-Replayed"] = "true"
                return trial
        else:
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

    # Only the trial-state checks are client errors. Any other failure
    # (including ValueErrors from libraries) goes to the central handler,
    # which logs it and returns a generic error.
    except TrialRequestError as error:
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

    # e.g. the trial stopped waiting between the check above and the resume.
    except TrialRequestError as error:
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

    # Only "Trial not found" / "not waiting" are client errors; failures while
    # the trial runs are recorded on the trial and reach the central handler.
    except TrialRequestError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )


@router.get("/", response_model=TrialHistoryResponse)
async def get_trial_history(
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    status: str | None = Query(None),
    search: str | None = Query(None, min_length=1, max_length=200),
    db: AsyncSession = Depends(get_db)
):
    filters = []

    # Filter by trial status
    if status and status.strip():
        filters.append(Trial.status == status.strip())

    # Search by case name
    if search and search.strip():
        filters.append(
            Case.title.ilike(f"%{search.strip()}%")
        )

    # Count filtered trials
    count_query = (
        select(func.count(func.distinct(Trial.id)))
        .select_from(Trial)
        .outerjoin(Case, Trial.case_id == Case.id)
        .where(*filters)
    )

    total_result = await db.execute(count_query)
    total = total_result.scalar_one()

    # Fetch filtered and paginated trials
    query = (
        select(
            Trial,
            Case.title.label("case_name"),
            Verdict.outcome.label("verdict")
        )
        .outerjoin(Case, Trial.case_id == Case.id)
        .outerjoin(Verdict, Trial.id == Verdict.trial_id)
        .where(*filters)
        .order_by(
            Trial.created_at.desc(),
            Trial.id.desc()
        )
        .offset((page - 1) * limit)
        .limit(limit)
    )

    result = await db.execute(query)
    rows = result.all()

    trials = [
        TrialHistoryItem(
            id=row.Trial.id,
            case_id=row.Trial.case_id,
            case_name=row.case_name or "Unknown Case",
            status=row.Trial.status,
            created_at=row.Trial.created_at,
            completed_at=row.Trial.completed_at,
            verdict=row.verdict
        )
        for row in rows
    ]

    total_pages = (total + limit - 1) // limit

    return TrialHistoryResponse(
        trials=trials,
        total=total,
        page=page,
        limit=limit,
        total_pages=total_pages
    )


@router.get("/{trial_id}/details")
async def get_complete_trial_details(
    trial_id: int,
    db: AsyncSession = Depends(get_db)
):
    # 1. Fetch trial
    trial = await db.get(Trial, trial_id)

    if not trial:
        raise HTTPException(
            status_code=404,
            detail="Trial not found"
        )

    # 2. Fetch associated case
    case = await db.get(Case, trial.case_id)

    # 3. Fetch evidence
    evidence_result = await db.execute(
        select(Evidence)
        .where(Evidence.case_id == trial.case_id)
        .order_by(Evidence.id)
    )
    evidence_records = evidence_result.scalars().all()

    evidence = [
        {
            "id": item.id,
            "evidence_code": item.evidence_code,
            "title": item.title,
            "description": item.description,
            "evidence_type": item.evidence_type,
            "content": item.content,
            "origin": item.origin,
            "verification_status": item.verification_status,
            "created_at": item.created_at
        }
        for item in evidence_records
    ]

    # 4. Fetch witnesses
    witness_result = await db.execute(
        select(Witness)
        .where(Witness.case_id == trial.case_id)
        .order_by(Witness.id)
    )
    witness_records = witness_result.scalars().all()

    witnesses = [
        {
            "id": item.id,
            "name": item.name,
            "role": item.role,
            "knowledge_profile": item.knowledge_profile,
            "original_statement": item.original_statement
        }
        for item in witness_records
    ]

    # 5. Fetch arguments
    argument_result = await db.execute(
        select(TrialArgument)
        .where(TrialArgument.trial_id == trial_id)
        .order_by(TrialArgument.id)
    )
    argument_records = argument_result.scalars().all()

    arguments = {
        "prosecution": [],
        "defense": [],
        "other": []
    }

    for item in argument_records:
        argument_data = {
            "id": item.id,
            "agent": item.agent,
            "action": item.action,
            "argument": item.argument,
            "supporting_evidence": parse_json_field(
                item.supporting_evidence
            ),
            "challenged_argument": item.challenged_argument,
            "reasoning": item.reasoning,
            "created_at": item.created_at
        }

        agent = item.agent.lower()

        if "prosecut" in agent:
            arguments["prosecution"].append(argument_data)
        elif "defense" in agent:
            arguments["defense"].append(argument_data)
        else:
            arguments["other"].append(argument_data)

    # 6. Fetch witness testimonies with witness names
    testimony_result = await db.execute(
        select(
            WitnessTestimony,
            Witness.name.label("witness_name")
        )
        .outerjoin(
            Witness,
            WitnessTestimony.witness_id == Witness.id
        )
        .where(WitnessTestimony.trial_id == trial_id)
        .order_by(WitnessTestimony.id)
    )

    testimony_records = testimony_result.all()

    testimonies = [
        {
            "id": row.WitnessTestimony.id,
            "witness_id": row.WitnessTestimony.witness_id,
            "witness_name": row.witness_name,
            "questioner": row.WitnessTestimony.questioner,
            "question": row.WitnessTestimony.question,
            "response": row.WitnessTestimony.response,
            "knowledge_status": row.WitnessTestimony.knowledge_status,
            "supporting_evidence": parse_json_field(
                row.WitnessTestimony.supporting_evidence
            ),
            "contradicts_previous_statement":
                row.WitnessTestimony.contradicts_previous_statement,
            "created_at": row.WitnessTestimony.created_at
        }
        for row in testimony_records
    ]

    # 7. Fetch verdict
# 7. Fetch verdict
    verdict_record = await get_verdict_by_trial_id(
        db,
        trial_id
    )

    verdict = None

    if verdict_record:
        verdict = {
            "outcome": verdict_record.get("outcome"),
            "accused": verdict_record.get("accused"),
            "prosecution_assessment": verdict_record.get(
                "prosecution_assessment"
            ),
            "defense_assessment": verdict_record.get(
                "defense_assessment"
            ),
            "evidence_considered": parse_json_field(
                verdict_record.get("evidence_considered")
            ),
            "reasoning": verdict_record.get("reasoning"),
            "unresolved_questions": parse_json_field(
                verdict_record.get("unresolved_questions")
            ),
            "limitations": parse_json_field(
                verdict_record.get("limitations")
            ),
            "created_at": verdict_record.get("created_at")
        }

    # 8. Retrieve saved LangGraph checkpoint state
    config = {
        "configurable": {
            "thread_id": str(trial_id)
        }
    }

    evidence_findings = []
    checkpoint_available = False

    async for checkpointer in get_checkpointer():

        graph = compile_courtroom_graph(
            checkpointer=checkpointer
        )

        snapshot = await graph.aget_state(config)

        if snapshot and snapshot.values:
            checkpoint_available = True
            evidence_findings = (
                snapshot.values.get("evidence_findings", [])
            )

        break

    # 9. Return complete trial details
    response_data = {
        "trial_id": trial.id,
        "status": trial.status,
        "created_at": trial.created_at,
        "started_at": trial.started_at,
        "completed_at": trial.completed_at,
        "case": {
            "id": case.id,
            "title": case.title,
            "description": case.description,
            "case_type": case.case_type
        } if case else None,
        "evidence": evidence,
        "evidence_findings": evidence_findings,
        "witnesses": witnesses,
        "testimonies": testimonies,
        "arguments": arguments,
        "verdict": verdict,
        "checkpoint_available": checkpoint_available
    }

    find_coroutines(response_data)

    return response_data

    

def parse_json_field(value):
    if not value:
        return []

    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return value



@router.delete("/{trial_id}")
async def delete_trial(
    trial_id: int,
    db: AsyncSession = Depends(get_db)
):
    # 1. Check whether trial exists
    trial = await db.get(Trial, trial_id)

    if not trial:
        raise HTTPException(
            status_code=404,
            detail="Trial not found"
        )

    # 2. Prevent deletion of pending or running trials
    if trial.status in EXECUTING_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a pending or running trial"
        )

    # 3. Delete the trial and its dependent records in ONE transaction of
    #    the application database.
    try:
        await db.execute(
            delete(TrialArgument).where(
                TrialArgument.trial_id == trial_id
            )
        )

        await db.execute(
            delete(WitnessTestimony).where(
                WitnessTestimony.trial_id == trial_id
            )
        )

        await db.execute(
            delete(Verdict).where(
                Verdict.trial_id == trial_id
            )
        )

        await db.execute(
            delete(TrialEvent).where(
                TrialEvent.trial_id == trial_id
            )
        )

        # Idempotency keys that created this trial. SQLite can reuse a
        # deleted trial's ID, so a kept key could later replay an unrelated
        # trial. Same transaction: a failed delete restores them too.
        await db.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.scope == TRIAL_CREATE_SCOPE,
                IdempotencyKey.resource_id == trial_id
            )
        )

        # Conditional delete: re-checks the status atomically, so a resume
        # that started after step 2 makes this delete nothing (and the
        # whole transaction is rolled back below).
        deleted = await db.execute(
            delete(Trial)
            .where(
                Trial.id == trial_id,
                Trial.status.not_in(EXECUTING_STATUSES)
            )
            .execution_options(synchronize_session=False)
        )

        if deleted.rowcount != 1:
            await db.rollback()
            raise HTTPException(
                status_code=409,
                detail="Cannot delete a pending or running trial"
            )

        await db.commit()

    except HTTPException:
        raise

    except Exception:
        await db.rollback()
        logger.exception("Failed to delete trial %s", trial_id)

        raise HTTPException(
            status_code=500,
            detail="Failed to delete trial"
        )

    metrics.inc("trials_deleted")
    logger.info("Trial %s deleted", trial_id)

    # 4. Delete LangGraph checkpoints. They live in a separate SQLite
    #    database, so this cannot be part of the transaction above. It runs
    #    only after the trial is committed as deleted, so a failure never
    #    leaves a trial without its records. A leftover checkpoint is NOT
    #    harmless: SQLite can reuse this trial ID, so trial creation refuses
    #    an ID that still has a checkpoint (see ensure_no_existing_checkpoint).
    checkpoint_cleanup = "completed"

    try:
        async for checkpointer in get_checkpointer():
            await checkpointer.adelete_thread(
                str(trial_id)
            )
            break

    except Exception:
        checkpoint_cleanup = "failed"
        metrics.inc("checkpoint_cleanup_failures")
        logger.exception(
            "Trial %s deleted but its checkpoints could not be removed",
            trial_id
        )

    return {
        "success": True,
        "message": "Trial deleted successfully",
        "trial_id": trial_id,
        "checkpoint_cleanup": checkpoint_cleanup
    }
