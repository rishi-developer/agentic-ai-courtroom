
from datetime import datetime
from pydantic import BaseModel, ConfigDict


class VerdictResponse(BaseModel):
    id: int
    trial_id: int
    outcome: str
    accused: str
    prosecution_assessment: str
    defense_assessment: str
    evidence_considered: list[str]
    reasoning: str
    unresolved_questions: list[str]
    limitations: list[str]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
