"""Gateway result types and the flat schemas the LLM fills in.

Gemini accepts only part of JSON Schema, so LLM-facing schemas use plain strings, numbers, enums
and lists of small objects, with no bounds. Bounds are enforced when the agent copies the result
into the full domain model.

The LLM-facing models are described in comments, not docstrings: Pydantic would put a docstring
into the JSON schema sent to the model, changing the prompt and every cache key.
"""

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T", bound=BaseModel)

Thinking = Literal["minimal", "low", "medium", "high"]


class Usage(BaseModel):
    """Tokens one call used."""

    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0


class ToolRequest(BaseModel):
    """A tool call the model asked for."""

    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolDecl(BaseModel):
    """What the model is told about a tool: name, purpose, JSON schema of its arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


SwitchReason = Literal[
    "daily_quota",
    "rate_limit",
    "timeout",
    "server_error",
    "rejected",
    "model_gone",
    "paused",
    "no_time",
    "bad_answer",
    "prompt_too_large",
    "no_tokens",
]


class ModelSwitch(BaseModel):
    """One model that did not answer, why, and the model asked next (empty: none was left)."""

    from_model: str
    to_model: str
    reason: SwitchReason


class LLMResult(BaseModel, Generic[T]):  # noqa: UP046 - pydantic generic model
    """A gateway answer: the validated data or tool requests, usage and flags."""

    data: T | None = None
    tool_requests: list[ToolRequest] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    model: str = ""
    cached: bool = False
    repaired: bool = False
    calls: int = 0  # logical calls charged to the run budget (1, or 2 with a repair)
    used_fallback_model: bool = False
    used_backup_provider: bool = False  # answered by LLM_MODEL_BACKUP
    switches: list[ModelSwitch] = Field(default_factory=list)


# ----------------------------------------------------------------------------- flat schemas
# Short notes on the logs, suspects, specialist hints.
class LogObservationsLLM(BaseModel):
    observations: list[str]
    suspected_services: list[str]
    requested_specialists: list[Literal["cascade", "change"]]


class ToolPlanLLM(BaseModel):
    """Used only when the model answers the tool round with text instead of tool calls."""

    note: str


# One fix step: what, where, how, how to check it, and its source (empty when unknown).
class FixStepLLM(BaseModel):
    action: str
    risk: Literal["low", "medium", "high"]
    where: str
    how: str
    check: str
    source_ref: str


# One alternative cause.
class AlternativeLLM(BaseModel):
    category: str
    origin_service: str
    statement: str
    supporting_refs: list[str]
    score: float


# The report as the model drafts it.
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


# A rewritten search query.
class QueryRewriteLLM(BaseModel):
    query: str


# The verifier's unsupported claims and verdict.
class GroundingLLM(BaseModel):
    unsupported_claims: list[str]
    verdict: Literal["supported", "partially", "unsupported"]
    # numbers of the fix steps that neither a shown document nor the log evidence supports
    unsupported_steps: list[int] = []


# One step to try, with the number of the web page it comes from.
class WebStepLLM(BaseModel):
    action: str
    risk: Literal["low", "medium", "high"]
    how: str
    check: str
    source: int


# A solution suggested from web pages; not useful when no page deals with the problem.
class WebSolutionLLM(BaseModel):
    useful: bool
    cause: str
    steps: list[WebStepLLM]
