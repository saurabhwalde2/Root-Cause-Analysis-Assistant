"""RCAState: the one object agents share (they never call each other).

Each agent writes one output field, plus the shared bookkeeping fields `budget`,
`activated_agents` and `errors` (the last two append through reducers, so the two specialists
can run in the same step).
"""

import operator
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.report import RootCauseReport
from rca.taxonomy import RootCauseCategory, ServiceId


class Budget(BaseModel):
    """What a run may still spend: model calls, tokens, searches, regenerations."""

    llm_calls_used: int = 0
    max_llm_calls: int = 5
    tokens_used: int = 0
    max_tokens: int = 25_000
    search_attempts: int = 0
    max_search_attempts: int = 2  # initial + one expansion
    regenerations: int = 0
    max_regenerations: int = 1

    @property
    def calls_left(self) -> int:
        """Model calls left; none once the token budget is used up."""
        if self.tokens_used >= self.max_tokens:
            return 0
        return max(0, self.max_llm_calls - self.llm_calls_used)


class CascadeReport(BaseModel):
    """How a failure spread: the chain from origin to edge, and every service that failed."""

    chain: list[ServiceId] = Field(default_factory=list)  # origin first, edge last
    blast_radius: list[ServiceId] = Field(default_factory=list)


class VerificationResult(BaseModel):
    """The verifier's verdict and what it found."""

    verdict: Literal["ok", "revise", "needs_human"]
    invalid_refs: list[str] = Field(default_factory=list)
    category_grounded: bool = True
    has_evidence: bool = True
    unsupported_claims: list[str] = Field(default_factory=list)
    llm_checked: bool = False
    notes: list[str] = Field(default_factory=list)


class HumanReview(BaseModel):
    """A reviewer's decision, with corrections if any."""

    decision: Literal["approved", "corrected", "rejected"]
    corrected_category: RootCauseCategory | None = None
    corrected_origin: ServiceId | None = None
    comments: str | None = Field(default=None, max_length=2000)
    reviewer: str = "local-user"


class StepError(BaseModel):
    """A step that failed; non-critical ones let the run carry on."""

    agent: str
    error: str
    critical: bool = False


RunStatus = Literal["running", "awaiting_review", "completed", "failed"]


class RCAState(BaseModel):
    """Everything one run knows; each agent writes its own field."""

    run_id: str
    run_mode: Literal["demo", "eval", "test"] = "demo"
    deadline_at: float  # epoch seconds
    incident: IncidentInput
    log_findings: LogFindings | None = None
    correlation: CorrelationReport | None = None
    cascade: CascadeReport | None = None
    change: ChangeReport | None = None
    knowledge: KnowledgeResult | None = None
    report: RootCauseReport | None = None
    verification: VerificationResult | None = None
    review: HumanReview | None = None
    activated_agents: Annotated[list[str], operator.add] = Field(default_factory=list)
    errors: Annotated[list[StepError], operator.add] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    status: RunStatus = "running"
