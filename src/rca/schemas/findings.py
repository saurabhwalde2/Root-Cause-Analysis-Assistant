"""Outputs of the observation steps: log analysis and correlation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from rca.taxonomy import RootCauseCategory, ServiceId


class ErrorCluster(BaseModel):
    """Lines sharing a service and error code in the window, with samples."""

    service: ServiceId
    error_code: str | None
    count: int
    first_seen: datetime
    last_seen: datetime
    sample_log_ids: list[int] = Field(max_length=5)
    sample_message: str = Field(max_length=300)


class LatencyShift(BaseModel):
    """A service whose window p95 is well above its baseline p95."""

    service: ServiceId
    baseline_p95_ms: int
    window_p95_ms: int


class LogFindings(BaseModel):
    """What log analysis found in the window."""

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
    # The instruction-like lines hidden from the model, so a person can read them as stored.
    quarantined_log_ids: list[int] = Field(default_factory=list)
    truncated: bool = False  # some error clusters or messages were left out
    started_earlier: bool = False  # errors were under way at the earliest start we may read

    def outside_window(self) -> bool:
        """Whether errors come from lines added to the incident with a time outside the window."""
        return any(
            cluster.first_seen < self.window_start or cluster.last_seen > self.window_end
            for cluster in self.clusters
        )


class Hypothesis(BaseModel):
    """A candidate root cause with its origin, references and score."""

    statement: str = Field(max_length=300)
    category: RootCauseCategory
    origin_service: ServiceId | None
    supporting_refs: list[str] = Field(default_factory=list)
    score: float = Field(ge=0, le=1)


class TimelineEntry(BaseModel):
    """When a service first failed, how, and the log line that shows it."""

    ts: datetime
    service: ServiceId
    signal: str  # error code, or "latency" for a latency anomaly
    ref_id: str


Pattern = Literal["single", "cascading", "multiple_independent", "unclear"]


class CorrelationReport(BaseModel):
    """Where the failure started, how it spread, and the timeline."""

    origin_service: ServiceId | None
    origin_share: float = Field(ge=0, le=1)  # share of failing traces whose first failure is here
    pattern: Pattern
    first_error_at: datetime | None
    timeline: list[TimelineEntry] = Field(default_factory=list, max_length=20)
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=3)
    traces_examined: int = 0
    recent_changes: list[str] = Field(default_factory=list)  # change IDs in the lookback
    truncated: bool = False  # more failing spans than the tool returns; the latest were not read

    def failure_share(self) -> str:
        """How the origin was found, in words: its share of failing requests, or why none."""
        if self.traces_examined:
            return (
                f"fails first in {self.origin_share:.0%} of {self.traces_examined} failing requests"
            )
        if self.origin_service is None:
            return "no request failed and no error code was logged in the window"
        return "no user request failed in the window; named from the error codes it logged"
