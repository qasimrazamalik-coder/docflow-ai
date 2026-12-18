"""Pydantic models: API contracts and the structured outputs the LLM must return."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, field_validator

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
    sentence: str = ""  # the cited sentence, highlighted in the passage panel; empty on answers saved earlier


class Passage(BaseModel):
    """One indexed chunk of a document, as the citation panel shows it, with its neighbours' positions."""

    document_id: str
    filename: str
    page: int | None
    idx: int
    text: str
    prev_idx: int | None
    next_idx: int | None
    total: int


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    email: str
    role: str


class Turn(BaseModel):
    question: str = Field(max_length=1000)
    answer: str = Field(max_length=20000)

    @field_validator("answer")
    @classmethod
    def _shorten(cls, value: str) -> str:
        # History only helps resolve references ("and when is it due?"); a long earlier answer must not fail the request.
        return value[:3000]


class QuestionRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    document_ids: list[str] = Field(default_factory=list, max_length=50)
    # Follow-up questions: the thread they belong to and its last few turns, oldest first.
    thread_id: str | None = Field(default=None, max_length=36)
    history: list[Turn] = Field(default_factory=list, max_length=6)


class Difference(BaseModel):
    topic: str = ""
    document_a: str = ""
    document_b: str = ""
    significance: Literal["high", "medium", "low"] = "medium"

    @field_validator("topic", "document_a", "document_b")
    @classmethod
    def _trim(cls, v: str) -> str:
        return " ".join(str(v).split())[:600]


class Comparison(BaseModel):
    summary: str = ""
    differences: list[Difference] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)

    @field_validator("differences")
    @classmethod
    def _cap(cls, values: list[Difference]) -> list[Difference]:
        return values[:40]


class CompareRequest(BaseModel):
    document_a: str = Field(max_length=36)
    document_b: str = Field(max_length=36)


class AnswerResponse(BaseModel):
    id: str
    thread_id: str | None = None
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


# --- Type-specific fields: the LLM extracts values, Python decides the checks (checks.py) ---

# Models often send null for a missing text field; store it as "" instead of rejecting the whole answer.
Text = Annotated[str, BeforeValidator(lambda v: "" if v is None else v)]


class LineItem(BaseModel):
    description: Text = ""
    quantity: float | None = None
    unit_price: float | None = None
    line_total: float | None = None


class InvoiceFields(BaseModel):
    invoice_number: Text = ""
    currency: Text = ""
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: float | None = None
    other_charges: float | None = Field(
        default=None, description="Shipping, delivery or fees added after the subtotal; discounts after it negative"
    )
    tax_rate: float | None = None
    tax_amount: float | None = None
    total: float | None = None
    issue_date: Text = ""
    due_date: Text = ""


class ContractFields(BaseModel):
    start_date: Text = ""
    end_date: Text = ""
    term_months: int | None = Field(default=None, ge=0, le=1200)
    auto_renews: bool | None = None
    notice_period_days: int | None = Field(default=None, ge=0, le=3650)
    termination_fee: Text = ""
    governing_law: Text = ""
    signatories: list[str] = Field(default_factory=list)


class MeetingAction(BaseModel):
    task: Text
    owner: Text = ""
    due_date: Text = ""


class MeetingFields(BaseModel):
    action_items: list[MeetingAction] = Field(default_factory=list)


class Check(BaseModel):
    id: str
    label: str
    status: Literal["pass", "warn", "fail"]
    detail: str
