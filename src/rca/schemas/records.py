"""Records written by the data generator and loaded by rca-seed."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from rca.taxonomy import Difficulty, RootCauseCategory, ServiceId, Severity

INCIDENT_ID_PATTERN = r"^INC-\d{4,6}$"


class _Record(BaseModel):
    """Generator records are immutable and reject unknown fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class LogEvent(_Record):
    """One generated log line (unmasked; rca-seed masks it on load)."""

    ts: datetime
    service: ServiceId
    host: str
    level: Literal["DEBUG", "INFO", "WARN", "ERROR", "FATAL"]
    error_code: str | None = None
    message: str
    correlation_id: str | None = None
    span_id: str | None = None
    http_status: int | None = None
    latency_ms: int | None = None
    attrs: dict[str, Any] = Field(default_factory=dict)
    dataset_tag: str | None = None


class ChangeEvent(_Record):
    """One deploy, config change, flag, key rotation or migration."""

    change_id: str
    ts: datetime
    service: ServiceId
    change_type: Literal["deploy", "config", "feature_flag", "key_rotation", "migration"]
    version: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class Incident(_Record):
    """A ticket as a user filed it (no labels)."""

    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)
    title: str = Field(max_length=200)
    severity: Severity
    symptom: str = Field(max_length=2000)
    reported_at: datetime
    affected_services: list[ServiceId] = Field(default_factory=list)


class GroundTruth(_Record):
    """The label of one incident; loaded only into the eval schema."""

    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)
    split: Literal["dev", "test", "it"]  # "it": the internal IT dataset
    scenario_type: str
    difficulty: Difficulty
    root_cause_category: RootCauseCategory
    acceptable_categories: list[RootCauseCategory] = Field(default_factory=list)
    origin_service: ServiceId | None
    key_fix_actions: list[str] = Field(default_factory=list)
    relevant_doc_ids: list[str] = Field(default_factory=list)
    hidden_cause: str | None = None
