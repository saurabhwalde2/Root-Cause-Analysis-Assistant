"""RCAState: the one object agents share (they never call each other).

Each agent writes one output field, plus the shared bookkeeping fields `budget`,
`activated_agents` and `errors` (the last two append through reducers, so the two specialists
can run in the same step).
"""

import operator
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.report import RootCauseReport
from rca.schemas.web import WebSuggestion
from rca.taxonomy import RootCauseCategory, ServiceId


class Budget(BaseModel):
    """What a run may still spend: model calls, tokens, searches, regenerations."""

    llm_calls_used: int = 0
    max_llm_calls: int = 5
    tokens_used: int = 0
    max_tokens: int = 18_000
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
    unsupported_steps: list[int] = Field(default_factory=list)  # fix step numbers
    llm_checked: bool = False
    notes: list[str] = Field(default_factory=list)


class StepVerdict(BaseModel):
    """A reviewer's view of one suggested fix step, by its number in the report."""

    order: int = Field(ge=1, le=10)
    verdict: Literal["good", "wrong", "not_tried"]
    note: str | None = Field(default=None, max_length=500)


class HumanReview(BaseModel):
    """A reviewer's decision, with corrections and per-step verdicts if any."""

    decision: Literal["approved", "corrected", "rejected"]
    corrected_category: RootCauseCategory | None = None
    corrected_origin: ServiceId | None = None
    comments: str | None = Field(default=None, max_length=2000)
    reviewer: str = "local-user"
    step_verdicts: list[StepVerdict] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _one_verdict_per_step(self) -> "HumanReview":
        """Each step is judged at most once, and the list is kept in step order."""
        orders = [verdict.order for verdict in self.step_verdicts]
        if len(orders) != len(set(orders)):
            raise ValueError("each fix step can have only one verdict")
        self.step_verdicts.sort(key=lambda verdict: verdict.order)
        return self


class StepError(BaseModel):
    """A step that failed; non-critical ones let the run carry on."""

    agent: str
    error: str
    critical: bool = False


RunMode = Literal["demo", "eval", "test"]
RunStatus = Literal["running", "awaiting_review", "completed", "failed"]


class RCAState(BaseModel):
    """Everything one run knows; each agent writes its own field."""

    run_id: str
    run_mode: RunMode = "demo"
    deadline_at: float  # epoch seconds
    incident: IncidentInput
    paste_ids: list[int] = Field(default_factory=list)  # the incident's pasted logs at the start
    pasted_without_time: bool = False  # some of those lines got the report time instead
    log_findings: LogFindings | None = None
    correlation: CorrelationReport | None = None
    cascade: CascadeReport | None = None
    change: ChangeReport | None = None
    knowledge: KnowledgeResult | None = None
    report: RootCauseReport | None = None
    verification: VerificationResult | None = None
    web_suggestion: WebSuggestion | None = None  # beside the report, never part of it
    review: HumanReview | None = None
    activated_agents: Annotated[list[str], operator.add] = Field(default_factory=list)
    errors: Annotated[list[StepError], operator.add] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    status: RunStatus = "running"
    used_backup_provider: bool = False  # LLM_MODEL_BACKUP answered in at least one step
