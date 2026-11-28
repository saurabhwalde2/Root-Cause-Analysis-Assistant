"""API request bodies. Unknown fields are rejected; IDs are pattern-checked; free text is free."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from rca.schemas.records import INCIDENT_ID_PATTERN
from rca.taxonomy import RootCauseCategory, ServiceId, Severity


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnalyzeRequest(_Body):
    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)


class ReviewRequest(_Body):
    decision: Literal["approved", "corrected", "rejected"]
    corrected_category: RootCauseCategory | None = None
    corrected_origin: ServiceId | None = None
    comments: str | None = Field(default=None, max_length=2000)


class IncidentCreate(_Body):
    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)
    title: str = Field(min_length=3, max_length=200)
    symptom: str = Field(min_length=3, max_length=2000)
    severity: Severity
    reported_at: datetime
    affected_services: list[ServiceId] = Field(default_factory=list, max_length=10)
