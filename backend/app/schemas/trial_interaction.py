
from pydantic import BaseModel, Field


class JudgeQuestionRequest(BaseModel):
    question: str = Field(min_length=5, max_length=1000)


class TrialEvidenceRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=5)
    evidence_type: str = Field(min_length=3, max_length=100)
    content: str = Field(min_length=5)


class TrialResumeRequest(BaseModel):
    action: str = Field(min_length=1)