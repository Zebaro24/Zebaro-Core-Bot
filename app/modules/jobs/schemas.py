"""The Jobs API's response models — /openapi.json is half of the contract (docs/contracts/jobs-api.md)."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.jobs.report.query import STATUSES, TIERS
from app.modules.jobs.status import journal, status


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorBody(BaseModel):
    error: ErrorDetail


class JobCopy(BaseModel):
    id: str
    source: str
    status: str | None = Field(default=None, description="Its status; null for a stored copy no longer found")


class JobSummary(BaseModel):
    id: str
    title: str
    company: str | None
    source: str
    url: str
    found_at: str | None
    published_at: str | None
    # Plain strings, the enums in the description: a value the bot adds later must not fail the page.
    status: str = Field(description=" | ".join(STATUSES))
    status_reason_code: str | None
    status_reason: str | None
    status_changed_at: str | None
    tier: str = Field(description=" | ".join(TIERS))
    filter_reason: str | None
    stack: list[str]
    work_format: str | None
    english: str | None
    required_years: int | None
    salary: str | None
    search: str | None
    duplicate_of: str | None
    cv: str | None = Field(default=None, description="The CV it fits: backend | fullstack | ai")
    cv_sent: str | None = Field(
        default=None, description="The CV the application went with: backend | fullstack | ai | universal"
    )
    copies: list[JobCopy] = Field(
        default_factory=list,
        description="The same vacancy on other boards or reposted later (its group), oldest first",
    )


class JobListItem(JobSummary):
    description: str | None = Field(default=None, description="Only with with_description=true")


class HistoryEvent(BaseModel):
    id: str
    occurred_at: str | None = Field(description="When it happened (the e-mail's date); analytics go by it")
    recorded_at: str | None = Field(description="When the bot wrote it")
    from_: str = Field(alias="from")
    to: str
    actor: str = Field(description="ai | user | system")
    reason_code: str | None
    suggested_code: str | None
    reason: str | None
    evidence: str | None
    approximate: bool = Field(description="The time is a guess: kept out of the response times")
    undo_of: str | None = Field(description="The event this one took back")
    cause: str | None = Field(description="The event on another copy that made this one (a repeat)")


class JobFull(JobSummary):
    description: str
    location: str | None
    countries: str | None
    applicants: int | None
    warnings: list[str]
    cv_match: list[str] = Field(default_factory=list, description="The CV's skills the vacancy names")
    cv_gaps: list[str] = Field(default_factory=list, description="Required, and not in the CV")
    cv_gaps_plus: list[str] = Field(default_factory=list, description="Not in the CV, only nice to have")
    requirements: str | None = Field(
        default=None, description="The must-have section of the description as written; null when it has none"
    )
    work_hours: list[str] = Field(
        default_factory=list, description="The description's lines about hours, time zone or schedule"
    )
    history: list[HistoryEvent] = Field(default_factory=list, description="Status events, oldest first")


class StatusPatch(BaseModel):
    """PATCH /jobs/{id}/status. Unknown fields are refused: a typo must not pass as "no reason"."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(description=" | ".join(status.WRITABLE))
    expected_status: str = Field(description="The status the client saw; another one now → 409")
    actor: str = Field(description="ai | user")
    reason_code: str | None = Field(default=None, description="From GET /jobs/reasons for the new status")
    suggested_code: str | None = Field(default=None, description="With reason_code 'other': the code that would fit")
    reason: str | None = Field(default=None, description="Free text: what exactly they said")
    evidence: str | None = Field(default=None, description="Required for ai: the Gmail message id or a quote")
    occurred_at: str | None = Field(default=None, description="When it happened, ISO 8601; default now")


class StatusResult(BaseModel):
    changed: bool
    job: JobFull
    telegram: str = Field(description="queued | skipped")


class Reason(BaseModel):
    code: str
    description: str


class ReasonList(BaseModel):
    statuses: dict[str, list[Reason]]


class JobList(BaseModel):
    scope: Literal["own_searches"]
    items: list[JobListItem]
    next_cursor: str | None


class Reached(BaseModel):
    applied: int
    replied: int
    interview: int
    offer: int


class RejectedAfter(BaseModel):
    applied: int
    replied: int
    interview: int
    unknown: int


class Reasons(BaseModel):
    rejected_by_employer: dict[str, int]
    mismatch: dict[str, int]
    not_interested: dict[str, int]
    filtered_out: dict[str, int]


class FunnelGroup(BaseModel):
    key: str
    label: str
    found: int
    repeats: int
    filtered_out: int
    surfaced: int
    tiers: dict[str, int]
    decided: int
    new: int
    opened: int
    clicks: int
    reached: Reached
    applied_with: dict[str, int] = Field(description="Applications by the CV they went with (cv_sent)")
    status: dict[str, int]
    rejected_after: RejectedAfter
    reasons: Reasons
    apply_rate: float | None
    reply_rate: float | None
    median_hours_to_decision: float | None


class JournalItem(BaseModel):
    id: str
    occurred_at: str | None
    recorded_at: str | None
    kind: str = Field(description=" | ".join(journal.KINDS))
    text: str
    actor: str


class Funnel(BaseModel):
    scope: Literal["own_searches"]
    by: Literal["found"] = "found"
    from_: str | None = Field(alias="from")
    to: str | None
    group_by: str
    groups: list[FunnelGroup]
    journal: list[JournalItem] | None = Field(
        default_factory=list, description="The owner's changes in the period; null when it could not be read"
    )
    journal_error: str | None = Field(
        default=None, description='unavailable: the journal could not be read; null journal is not "no changes"'
    )


class Transition(BaseModel):
    from_: str = Field(alias="from")
    to: str
    count: int


class TimeToReply(BaseModel):
    count: int
    median_hours: float | None
    p75_hours: float | None


class EventGroup(BaseModel):
    key: str
    label: str
    events: int
    entered: dict[str, int]
    transitions: list[Transition]
    applied: int
    reached: Reached
    rejections: dict[str, dict[str, int]] = Field(description="stage (from) → reason_code → count")
    reply_rate: float | None
    interview_rate: float | None
    time_to_reply: TimeToReply


class EventFunnel(BaseModel):
    scope: Literal["own_searches"]
    by: Literal["event"]
    from_: str | None = Field(alias="from")
    to: str | None
    group_by: str
    groups: list[EventGroup]
    journal: list[JournalItem] | None
    journal_error: str | None = Field(
        default=None, description='unavailable: the journal could not be read; null journal is not "no changes"'
    )


class JournalPost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(description=" | ".join(journal.KINDS))
    text: str = Field(description=f"What changed and why, up to {journal.MAX_TEXT} characters")
    occurred_at: str | None = Field(default=None, description="When the change was made, ISO 8601; default now")
    actor: str = Field(default="user", description=" | ".join(journal.ACTORS))


class JournalList(BaseModel):
    items: list[JournalItem]


class Digest(BaseModel):
    scope: Literal["own_searches"]
    period_days: int
    from_: str | None = Field(alias="from")
    to: str | None
    market: dict[str, Any]
    me: dict[str, Any]
    market_insights: list[dict[str, Any]]
    my_insights: list[dict[str, Any]]
    silent_sources: list[str]
    sources: dict[str, Any] | None = None
