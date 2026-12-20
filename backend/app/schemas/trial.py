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