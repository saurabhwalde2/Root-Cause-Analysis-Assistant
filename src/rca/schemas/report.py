"""The root-cause report returned to the engineer."""

from typing import Literal

from pydantic import BaseModel, Field

from rca.schemas.findings import Hypothesis
from rca.taxonomy import RootCauseCategory, ServiceId

MAX_FIX_STEPS = 10  # the most a review can judge: app.review_step_verdicts takes steps 1 to 10


class FixStep(BaseModel):
    """One suggested fix step: what to do, where, how, how to check it; never run by us."""

    order: int
    action: str = Field(max_length=300)
    risk: Literal["low", "medium", "high"]
    where: str | None = Field(default=None, max_length=200)  # service, setting or system
    how: str | None = Field(default=None, max_length=400)
    check: str | None = Field(default=None, max_length=300)  # how to tell it worked
    source_ref: str | None = None  # the kb: chunk the step comes from, if any
    unsupported: bool = False  # the fact check found no evidence for this step


class RootCauseReport(BaseModel):
    """The report the engineer reviews."""

    root_cause_category: RootCauseCategory
    origin_service: ServiceId | None
    summary: str = Field(max_length=600)
    reasoning_steps: list[str] = Field(min_length=1, max_length=6)
    confidence: float = Field(ge=0, le=1)
    evidence_refs: list[str] = Field(default_factory=list)
    alternative_hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=2)
    recommended_fix: list[FixStep] = Field(default_factory=list, max_length=MAX_FIX_STEPS)
    verification_steps: list[str] = Field(default_factory=list, max_length=5)
    escalate_to: str | None = None
    deterministic: bool = False  # True when produced without the LLM
