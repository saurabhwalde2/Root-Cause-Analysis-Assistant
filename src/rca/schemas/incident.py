"""The incident as the agents see it: masked ticket text plus the analysis window."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from rca.schemas.records import INCIDENT_ID_PATTERN
from rca.taxonomy import ServiceId, Severity


class TimeWindow(BaseModel):
    """A UTC time range."""

    model_config = ConfigDict(frozen=True)

    start: datetime
    end: datetime


class IncidentInput(BaseModel):
    """The incident as the agents see it: masked ticket text and its window."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)
    title: str = Field(max_length=200)
    symptom: str = Field(max_length=2000)
    severity: Severity
    reported_at: datetime
    affected_services: list[ServiceId] = Field(default_factory=list)
    window: TimeWindow
    widened: bool = False  # the window was widened once because it held no logs
