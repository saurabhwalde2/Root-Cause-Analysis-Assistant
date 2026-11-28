"""Outputs of the observation steps: log analysis and correlation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from rca.taxonomy import RootCauseCategory, ServiceId


class ErrorCluster(BaseModel):
    service: ServiceId
    error_code: str | None
    count: int
    first_seen: datetime
    last_seen: datetime
    sample_log_ids: list[int] = Field(max_length=5)
    sample_message: str = Field(max_length=300)


class LatencyShift(BaseModel):
    service: ServiceId
    baseline_p95_ms: int
    window_p95_ms: int


class LogFindings(BaseModel):
    window_start: datetime
    window_end: datetime
    total_events: int
    error_events: int
    clusters: list[ErrorCluster] = Field(max_length=15)
    latency_shifts: list[LatencyShift] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list, max_length=5)
    suspected_services: list[ServiceId] = Field(default_factory=list)
    requested_specialists: list[Literal["cascade", "change"]] = Field(default_factory=list)
    injection_flags: int = 0


class Hypothesis(BaseModel):
    statement: str = Field(max_length=300)
    category: RootCauseCategory
    origin_service: ServiceId | None
    supporting_refs: list[str] = Field(default_factory=list)
    score: float = Field(ge=0, le=1)


class TimelineEntry(BaseModel):
    ts: datetime
    service: ServiceId
    signal: str  # error code, or "latency" for a latency anomaly
    ref_id: str


Pattern = Literal["single", "cascading", "multiple_independent", "unclear"]


class CorrelationReport(BaseModel):
    origin_service: ServiceId | None
    origin_share: float = Field(ge=0, le=1)  # share of failing traces whose first failure is here
    pattern: Pattern
    first_error_at: datetime | None
    timeline: list[TimelineEntry] = Field(default_factory=list, max_length=20)
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=3)
    traces_examined: int = 0
    recent_changes: list[str] = Field(default_factory=list)  # change IDs in the lookback
