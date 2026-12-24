"""Tool argument models. The LLM sees their JSON schemas; code validates every call against them."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rca.taxonomy import ServiceId

MAX_WINDOW_HOURS = 6


KB_DOC_ID_PATTERN = r"^[A-Z]{2,4}-[\w-]{2,16}$"


class _Args(BaseModel):
    """Tool arguments reject unknown fields."""

    model_config = ConfigDict(extra="forbid")


class _Windowed(_Args):
    """Arguments with a time window of at most MAX_WINDOW_HOURS."""

    start: datetime
    end: datetime

    @model_validator(mode="after")
    def _bounded(self) -> "_Windowed":
        """Read a time without a zone as UTC; reject an empty, reversed or too long window."""
        if self.start.tzinfo is None:
            self.start = self.start.replace(tzinfo=UTC)
        if self.end.tzinfo is None:
            self.end = self.end.replace(tzinfo=UTC)
        if self.end <= self.start:
            raise ValueError("end must be after start")
        if (self.end - self.start).total_seconds() > MAX_WINDOW_HOURS * 3600:
            raise ValueError(f"window longer than {MAX_WINDOW_HOURS} h")
        return self


class ErrorSummaryArgs(_Windowed):
    """Error clusters by (service, error code) in a time window.

    Lines pasted into the incident count whatever their time, unless `window_only`.
    """

    window_only: bool = False


class QueryLogsArgs(_Windowed):
    """Raw log lines for one service in a time window, newest last."""

    service: ServiceId
    level: Literal["DEBUG", "INFO", "WARN", "ERROR", "FATAL"] | None = None
    error_code: str | None = Field(default=None, pattern=r"^[A-Z]{2,6}-\d{4}$")
    limit: int = Field(default=50, ge=1, le=200)


class FailingSpansArgs(_Windowed):
    """Failing spans (errors and latency anomalies) in a window, with per-service baselines."""


class ServiceGraphArgs(_Args):
    """The service catalogue: tiers, owners and dependencies."""


class DeployEventsArgs(_Windowed):
    """Deploys, config changes, key rotations and migrations in a window."""

    services: list[ServiceId] = Field(default_factory=list)


class SearchKbArgs(_Args):
    """Hybrid search over known issues, postmortems and runbooks."""

    query: str = Field(min_length=3, max_length=500)
    codes: list[str] = Field(default_factory=list, max_length=8)


class KbDocArgs(_Args):
    """One knowledge-base document by ID."""

    doc_id: str = Field(pattern=KB_DOC_ID_PATTERN)
