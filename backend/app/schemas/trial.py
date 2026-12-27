from pydantic import BaseModel, Field
from datetime import datetime


class TrialCreate(BaseModel):
    case_id: int = Field(gt=0)




class TrialResponse(BaseModel):
    id: int
    case_id: int
    status: str
    created_at: datetime

    model_config = {
        "from_attributes": True
    }


class TrialHistoryItem(BaseModel):
    id: int
    case_id: int
    case_name: str
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    verdict: str | None = None

    model_config = {
        "from_attributes": True
    }


class TrialHistoryResponse(BaseModel):
    trials: list[TrialHistoryItem]
    total: int
    page: int
    limit: int
    total_pages: int