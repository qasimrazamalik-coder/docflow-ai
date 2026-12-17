"""Pydantic models: API contracts and the structured outputs the LLM must return."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

DocumentType = Literal[
    "invoice", "contract", "report", "proposal", "resume", "policy", "meeting_notes", "letter", "other"
]


class Amount(BaseModel):
    value: str = Field(description="Amount as written, e.g. '$12,500.00'")
    context: str = Field(default="", description="What the amount refers to")

    @field_validator("value", "context")
    @classmethod
    def _trim(cls, v: str) -> str:
        return " ".join(str(v).split())[:400]  # model output can be any length; reports need bounded cells


class ExtractedInfo(BaseModel):
    """Structured fields pulled from one document."""

    document_type: DocumentType = "other"
    title: str = ""
    parties: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    amounts: list[Amount] = Field(default_factory=list)
    key_points: list[str] = Field(default_factory=list)
    action_items: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)

    @field_validator("parties", "dates", "key_points", "action_items", "risks")
    @classmethod
    def _trim_lists(cls, values: list[str]) -> list[str]:
        seen: list[str] = []
        for v in values:
            v = " ".join(str(v).split())[:400]
            if v and v not in seen:
                seen.append(v)
        return seen[:12]


class Insights(BaseModel):
    executive_summary: str = ""
    recommendations: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class Citation(BaseModel):
    ref: int
    document_id: str
    filename: str
    page: int | None
    chunk: int
    score: float
    snippet: str


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    email: str
    role: str


class QuestionRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    document_ids: list[str] = Field(default_factory=list, max_length=50)


class AnswerResponse(BaseModel):
    id: str
    question: str
    answer: str
    citations: list[Citation]
    model: str
    tier: str
    cached: bool
    tokens: int
    cost_usd: float


class StepStatus(BaseModel):
    name: str
    status: Literal["pending", "running", "completed", "failed", "skipped"]
    started_at: datetime | None = None
    finished_at: datetime | None = None
    detail: str = ""


class JobOut(BaseModel):
    id: str
    document_id: str
    status: str
    steps: list[StepStatus]
    error: str | None
    created_at: datetime
    finished_at: datetime | None
    report_id: str | None = None


class DocumentOut(BaseModel):
    id: str
    filename: str
    file_type: str
    size_bytes: int
    char_count: int
    page_count: int
    status: str
    created_at: datetime
    latest_job: JobOut | None = None
    report_id: str | None = None


class ReportOut(BaseModel):
    id: str
    document_id: str
    job_id: str
    filename: str
    document_type: str
    summary: str
    structured: dict
    markdown: str
    created_at: datetime


class LLMSettingsIn(BaseModel):
    provider: str = Field(max_length=40)
    base_url: str | None = Field(default=None, max_length=300)
    fast_model: str | None = Field(default=None, max_length=120)
    smart_model: str | None = Field(default=None, max_length=120)
    api_key: str | None = Field(default=None, max_length=500)
    clear_key: bool = False
