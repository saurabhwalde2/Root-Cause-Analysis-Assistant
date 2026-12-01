"""API request bodies. Unknown fields are rejected; IDs are pattern-checked; free text is free."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from rca.schemas.records import INCIDENT_ID_PATTERN
from rca.taxonomy import RootCauseCategory, ServiceId, Severity


def _drop_nul(value: Any) -> Any:
    """Remove NUL characters, which PostgreSQL cannot store in text (pasted terminal output)."""
    return value.replace("\x00", "") if isinstance(value, str) else value


FreeText = Annotated[str, BeforeValidator(_drop_nul)]


class _Body(BaseModel):
    """Request bodies reject unknown fields."""

    model_config = ConfigDict(extra="forbid")


class AnalyzeRequest(_Body):
    """Body of POST /analyze."""

    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)


class ReviewRequest(_Body):
    """Body of POST /runs/{id}/review."""

    decision: Literal["approved", "corrected", "rejected"]
    corrected_category: RootCauseCategory | None = None
    corrected_origin: ServiceId | None = None
    comments: FreeText | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _correction_says_what_is_right(self) -> "ReviewRequest":
        """A correction names the right category or origin; other decisions name neither."""
        corrects = self.corrected_category is not None or self.corrected_origin is not None
        if self.decision == "corrected" and not corrects:
            raise ValueError("a correction needs corrected_category or corrected_origin")
        if self.decision != "corrected" and corrects:
            raise ValueError("corrected_category and corrected_origin go with 'corrected' only")
        return self


class IncidentCreate(_Body):
    """Body of POST /incidents: a custom incident."""

    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)
    title: FreeText = Field(min_length=3, max_length=200)
    symptom: FreeText = Field(min_length=3, max_length=2000)
    severity: Severity
    reported_at: datetime
    affected_services: list[ServiceId] = Field(default_factory=list, max_length=10)
