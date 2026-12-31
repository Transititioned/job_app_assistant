"""Versioned contracts. Every stage reads and writes these, as JSON files."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


class Contract(BaseModel):
    """Same major version is accepted, any other is refused. Unknown fields survive a round trip."""
    model_config = ConfigDict(extra="allow")
    SCHEMA: ClassVar[str] = ""
    VERSION: ClassVar[str] = "1.0.0"
    schema_id: str = ""
    schema_version: str = ""
    produced_by: str = "jobfriend"
    produced_at: datetime = Field(default_factory=now)

    @model_validator(mode="after")
    def _check(self):
        self.schema_id = self.schema_id or self.SCHEMA
        self.schema_version = self.schema_version or self.VERSION
        if self.schema_id != self.SCHEMA:
            raise ValueError(f"expected {self.SCHEMA}, got {self.schema_id}")
        if self.schema_version.split(".")[0] != self.VERSION.split(".")[0]:
            raise ValueError(f"{self.SCHEMA} {self.schema_version} is not supported (this version reads {self.VERSION})")
        return self


class JobPosting(Contract):
    SCHEMA = "jobfriend.job_posting"
    posting_id: str
    source: Literal["ats", "email", "manual", "other"] = "manual"
    source_url: str | None = None
    apply_url: str | None = None
    platform: str | None = None
    external_ids: dict[str, str] = Field(default_factory=dict)
    advertiser: str = "Unknown advertiser"
    employer: str | None = None
    title: str
    location: str | None = None
    work_type: str | None = None
    salary_text: str | None = None
    closes_on: date | None = None
    description: str
    description_sha256: str = ""
    captured_at: datetime = Field(default_factory=now)

    @property
    def company(self) -> str:
        return self.employer or self.advertiser


class SourceQuote(BaseModel):
    source: str            # résumé variant ID, or "human"
    quote: str


class EvidenceItem(Contract):
    SCHEMA = "jobfriend.evidence_item"
    evidence_id: str
    kind: Literal["achievement", "summary", "skill", "qualification"] = "achievement"
    claim: str
    employer: str | None = None
    role: str | None = None
    period: str | None = None
    metrics: list[str] = Field(default_factory=list)
    sources: list[SourceQuote] = Field(default_factory=list)
    status: Literal["stated", "confirmed", "inferred", "rejected"] = "stated"
    may_name_client: bool = True


class ResumeVariant(Contract):
    SCHEMA = "jobfriend.resume_variant"
    variant_id: str
    internal_label: str
    original_name: str
    sha256: str
    use_for: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class Requirement(BaseModel):
    text: str
    kind: Literal["mandatory", "desirable"] = "mandatory"
    is_criterion: bool = False
    evidence_ids: list[str] = Field(default_factory=list)
    match: Literal["met", "partial", "gap", "unknown"] = "unknown"
    note: str = ""


class ResumeRank(BaseModel):
    variant_id: str
    score: int
    reasons: list[str] = Field(default_factory=list)


class Assessment(Contract):
    SCHEMA = "jobfriend.assessment"
    posting_id: str
    requirements: list[Requirement] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)      # things that may rule the user out
    fit: int = 0
    recommendation: Literal["apply", "consider", "skip"] = "consider"
    resume_ranking: list[ResumeRank] = Field(default_factory=list)
    priority: int = 0                                     # 0 unset, 1 low to 3 high; set by a person


Decision = Literal["pending", "accepted", "rejected", "edited"]


class EditOp(BaseModel):
    edit_id: str
    op: Literal["replace_text", "reorder", "insert", "remove"]
    anchor: str
    order: list[str] = Field(default_factory=list)       # reorder only
    before: str | None = None
    after: str | None = None
    reason: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    decision: Decision = "pending"


class DocumentRef(BaseModel):
    role: Literal["resume", "cover_letter", "criteria"]
    employer_filename: str
    sha256: str
    pages: int | None = None
    internal_label: str = ""


class FieldAnswer(BaseModel):
    question: str
    options: list[str] = Field(default_factory=list)
    limit: int | None = None
    value: str | None = None
    source: Literal["profile", "bank", "generated", "human"] = "human"
    state: Literal["ready", "suggested", "needs_answer", "on_form"] = "needs_answer"
    reuse: Literal["stable", "time_bound", "role", "employer", "sensitive"] = "role"
    common: bool = False
    note: str = ""


class AnswerBankEntry(Contract):
    SCHEMA = "jobfriend.answer"
    answer_id: str
    question: str
    key: str                                              # normalised question
    options_hash: str = ""
    value: str
    reuse: Literal["stable", "time_bound", "role", "employer"] = "stable"
    employer_scope: str | None = None
    confirmed_on: date
    review_on: date | None = None


class Finding(BaseModel):
    severity: Literal["block", "warn"]
    where: str
    message: str


class LetterParagraph(BaseModel):
    text: str
    human: bool = False                                   # typed or changed by the person
    evidence_ids: list[str] = Field(default_factory=list)


class CriterionResponse(BaseModel):
    criterion: str
    text: str
    human: bool = False
    max_words: int | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class AIUse(BaseModel):
    provider: str
    model: str
    purpose: str
    at: datetime = Field(default_factory=now)
    evidence_ids: list[str] = Field(default_factory=list)


class Salary(BaseModel):
    """What you will put on this one form. It is kept apart from the ad's own salary text."""
    amount: float = Field(gt=0)
    currency: str = "AUD"
    period: Literal["annual", "daily", "hourly"] = "annual"
    basis: Literal["unstated", "excluding_super", "including_super"] = "unstated"


class ApplicationPack(Contract):
    SCHEMA = "jobfriend.application_pack"
    application_id: str
    posting_id: str
    variant_id: str | None = None
    edits: list[EditOp] = Field(default_factory=list)
    include_letter: bool = True
    letter: list[LetterParagraph] = Field(default_factory=list)
    criteria: list[CriterionResponse] = Field(default_factory=list)
    answers: list[FieldAnswer] = Field(default_factory=list)
    duplicate_override: str = ""
    documents: list[DocumentRef] = Field(default_factory=list)
    guard_findings: list[Finding] = Field(default_factory=list)
    ai_use: list[AIUse] = Field(default_factory=list)
    state: Literal["draft", "frozen"] = "draft"
    # Set by the FormFriend path only. Unset ones stay out of the approval hash, so older approvals still hold.
    mode: Literal["as_is"] | None = None
    salary: Salary | None = None
    applicant_name: str | None = None
    file_format: Literal["docx", "pdf"] | None = None
    recommended_variant_id: str | None = None


class Approval(Contract):
    SCHEMA = "jobfriend.approval"
    application_id: str
    pack_sha256: str
    approved_by: str
    approved_at: datetime = Field(default_factory=now)


Outcome = Literal["confirmed", "unconfirmed", "not_submitted", "abandoned"]


class SubmissionRecord(Contract):
    SCHEMA = "jobfriend.submission"
    application_id: str
    outcome: Outcome
    submitted_at: datetime | None = None
    pack_sha256: str
    confirmation_ref: str | None = None
    deviations: list[str] = Field(default_factory=list)


class ApplicationHandoff(Contract):
    SCHEMA = "jobfriend.application_handoff"
    event_id: str
    event_type: Literal["application.submitted", "application.unconfirmed", "application.abandoned"]
    application_id: str
    posting: JobPosting
    submission: SubmissionRecord
    documents: list[DocumentRef] = Field(default_factory=list)
    follow_up_on: date | None = None


class Profile(BaseModel):
    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    letter_sign_off: str = "Kind regards,"


class Settings(BaseModel):
    provider: Literal["none", "claude-cli", "anthropic", "openai"] = "none"
    model: str = ""
    base_url: str = ""                                    # OpenAI-compatible servers
    filename_pattern: str = "{name} - {document}"
    attach: Literal["pdf", "docx"] = "pdf"


CONTRACTS = [JobPosting, EvidenceItem, ResumeVariant, Assessment, ApplicationPack, AnswerBankEntry, Approval,
             SubmissionRecord, ApplicationHandoff]
