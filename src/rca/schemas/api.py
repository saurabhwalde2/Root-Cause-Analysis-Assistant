"""API request bodies. Unknown fields are rejected; IDs are pattern-checked; free text is free."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from rca.schemas.records import INCIDENT_ID_PATTERN
from rca.schemas.tools import KB_DOC_ID_PATTERN
from rca.taxonomy import RootCauseCategory, ServiceId, Severity


def _drop_nul(value: Any) -> Any:
    """Remove NUL characters, which PostgreSQL cannot store in text (pasted terminal output)."""
    return value.replace("\x00", "") if isinstance(value, str) else value


FreeText = Annotated[str, BeforeValidator(_drop_nul)]
# Upper and lower case are the same person, so names are stored in lower case.
Username = Annotated[
    str,
    BeforeValidator(lambda value: value.strip().lower() if isinstance(value, str) else value),
    Field(pattern=r"^[a-z0-9._-]{3,40}$"),
]
LogField = Literal["time", "level", "service", "message", "error_code", "trace"]
IncidentStatus = Literal["open", "in_progress", "resolved"]

# A custom incident's report time must be a date the system can work with: older dates and far
# future ones overflow when the analysis window or the dashboard trend shifts them.
EARLIEST_REPORT = datetime(2000, 1, 1, tzinfo=UTC)
MAX_REPORT_AHEAD = timedelta(days=1)


class _Body(BaseModel):
    """Request bodies reject unknown fields."""

    model_config = ConfigDict(extra="forbid")


class Credentials(_Body):
    """Body of POST /sign-in. The password is never logged or sent back."""

    username: Username
    password: SecretStr = Field(max_length=200)


class Registration(Credentials):
    """Body of POST /register."""

    password: SecretStr = Field(min_length=12, max_length=200)


class PasswordChange(_Body):
    """Body of POST /me/password. Neither password is logged or sent back."""

    current_password: SecretStr = Field(max_length=200)
    new_password: SecretStr = Field(min_length=12, max_length=200)


class UserChange(_Body):
    """Body of POST /users/{username}: a lead changes a role or switches the account on or off."""

    role: Literal["member", "lead"] | None = None
    active: bool | None = None


class Assignment(_Body):
    """Body of POST /incidents/{id}/assign; null takes the incident away from everyone."""

    assigned_to: Username | None


class AnalyzeRequest(_Body):
    """Body of POST /analyze."""

    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)


class StepVerdictBody(_Body):
    """One fix step's verdict in a review: good, wrong or not tried, with an optional note."""

    order: int = Field(ge=1, le=10)
    verdict: Literal["good", "wrong", "not_tried"]
    note: FreeText | None = Field(default=None, max_length=500)


class ReviewRequest(_Body):
    """Body of POST /runs/{id}/review. `step_verdicts` is optional; older clients omit it.

    `reviews_seen` is how many reviews the reviewer's page showed; the review is refused if the
    run has had others since. Without it nothing is checked.
    """

    decision: Literal["approved", "corrected", "rejected"]
    corrected_category: RootCauseCategory | None = None
    corrected_origin: ServiceId | None = None
    comments: FreeText | None = Field(default=None, max_length=2000)
    step_verdicts: list[StepVerdictBody] = Field(default_factory=list, max_length=10)
    reviews_seen: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _correction_says_what_is_right(self) -> "ReviewRequest":
        """A correction names the right category or origin; other decisions name neither."""
        corrects = self.corrected_category is not None or self.corrected_origin is not None
        if self.decision == "corrected" and not corrects:
            raise ValueError("a correction needs corrected_category or corrected_origin")
        if self.decision != "corrected" and corrects:
            raise ValueError("corrected_category and corrected_origin go with 'corrected' only")
        orders = [verdict.order for verdict in self.step_verdicts]
        if len(orders) != len(set(orders)):
            raise ValueError("each fix step can have only one verdict")
        return self


class WebDecision(_Body):
    """Body of POST /runs/{id}/web-suggestion/decision: worth trying, or not, and why."""

    decision: Literal["accepted", "rejected"]
    reason: FreeText | None = Field(default=None, max_length=500)


ErrorCode = Annotated[str, Field(pattern=r"^[A-Z]{2,6}-\d{4}$")]


class KbDraftCreate(_Body):
    """Body of POST /incidents/{id}/kb-drafts: a known problem written from a fixed incident.

    It reaches the knowledge base only after a person approves it and rca-kb-learn publishes it.
    """

    title: FreeText = Field(min_length=3, max_length=200)
    category: RootCauseCategory | None = None
    origin_service: ServiceId | None = None
    error_codes: list[ErrorCode] = Field(default_factory=list, max_length=5)
    symptoms: FreeText = Field(min_length=3, max_length=1000)
    cause: FreeText = Field(min_length=3, max_length=1000)
    fix: FreeText = Field(min_length=3, max_length=2000)
    verification: FreeText | None = Field(default=None, max_length=500)


class KbDocumentCreate(KbDraftCreate):
    """Body of POST /kb-documents: a new document, or a new version of `replaces_doc_id`.

    Like a fix from an incident, it is a draft until a person approves it.
    """

    replaces_doc_id: str | None = Field(default=None, pattern=KB_DOC_ID_PATTERN)


class KbDraftDecision(_Body):
    """Body of POST /kb-drafts/{id}/decision: approve or reject a waiting draft, or withdraw a
    published one, which search then leaves out for good."""

    decision: Literal["approve", "reject", "withdraw"]


class StatusChange(_Body):
    """Body of POST /incidents/{id}/status: an engineer moves the incident to a new status.

    `version` is the status_version the engineer last saw; the change is refused if the
    incident has changed since. `verified_check` names the check that showed it was fixed.
    """

    status: IncidentStatus
    version: int = Field(ge=0)
    comment: FreeText | None = Field(default=None, max_length=2000)
    verified_check: FreeText | None = Field(default=None, max_length=500)


class PastedText(_Body):
    """Body of POST /incidents/{id}/logs: log text or a log file, for this incident only."""

    text: FreeText = Field(min_length=1, max_length=2_000_000)
    format: Literal["text", "csv", "json"] = "text"
    # Which column of a file holds what; without it the usual names are looked for.
    columns: dict[LogField, Annotated[str, Field(max_length=200)]] | None = None
    service: ServiceId  # for lines that name no known system
    timezone: str = Field(max_length=60)  # for times without a zone, such as Asia/Kolkata
    save: bool = False  # false: only show how the text was read

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, name: str) -> str:
        """Reject a zone name the system does not know."""
        try:
            ZoneInfo(name)
        except (KeyError, ValueError, OSError):
            raise ValueError("is not a known time zone") from None
        return name


class IncidentCreate(_Body):
    """Body of POST /incidents: a custom incident."""

    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)
    title: FreeText = Field(min_length=3, max_length=200)
    symptom: FreeText = Field(min_length=3, max_length=2000)
    severity: Severity
    reported_at: datetime
    affected_services: list[ServiceId] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _plausible_report_time(self) -> "IncidentCreate":
        """Reject a report time before 2000 or more than a day ahead (a time with no offset
        is read as UTC, as the database does)."""
        moment = self.reported_at
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        if not EARLIEST_REPORT <= moment <= datetime.now(UTC) + MAX_REPORT_AHEAD:
            raise ValueError("reported_at must be between 2000-01-01 and one day from now")
        return self
