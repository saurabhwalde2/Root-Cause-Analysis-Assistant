"""Gateway result types and the flat schemas the LLM fills in.

Gemini accepts only part of JSON Schema, so LLM-facing schemas use plain strings, numbers, enums
and lists of small objects, with no bounds. Bounds are enforced when the agent copies the result
into the full domain model.
"""

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T", bound=BaseModel)

Thinking = Literal["minimal", "low", "medium", "high"]
Tier = Literal["default", "quality"]


class Usage(BaseModel):
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0


class ToolRequest(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolDecl(BaseModel):
    """What the model is told about a tool: name, purpose, JSON schema of its arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


class LLMResult(BaseModel, Generic[T]):  # noqa: UP046 (pydantic generic model)
    data: T | None = None
    tool_requests: list[ToolRequest] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    model: str = ""
    cached: bool = False
    repaired: bool = False
    calls: int = 0  # logical calls charged to the run budget (1, or 2 with a repair)
    used_fallback_model: bool = False


# ----------------------------------------------------------------------------- flat schemas
class LogObservationsLLM(BaseModel):
    observations: list[str]
    suspected_services: list[str]
    requested_specialists: list[Literal["cascade", "change"]]


class ToolPlanLLM(BaseModel):
    """Used only when the model answers the tool round with text instead of tool calls."""

    note: str


class FixStepLLM(BaseModel):
    action: str
    risk: Literal["low", "medium", "high"]


class AlternativeLLM(BaseModel):
    category: str
    origin_service: str
    statement: str
    supporting_refs: list[str]
    score: float


class RootCauseDraftLLM(BaseModel):
    root_cause_category: str
    origin_service: str
    summary: str
    reasoning_steps: list[str]
    confidence: float
    evidence_refs: list[str]
    alternative_hypotheses: list[AlternativeLLM]
    recommended_fix: list[FixStepLLM]
    verification_steps: list[str]
    escalate_to: str


class QueryRewriteLLM(BaseModel):
    query: str


class GroundingLLM(BaseModel):
    unsupported_claims: list[str]
    verdict: Literal["supported", "partially", "unsupported"]
