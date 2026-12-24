"""What an agent receives: its ports (gateway, tools), settings, and its share of the run budget.

Agents never import infrastructure; everything they need arrives here (RULES 3).
"""

from dataclasses import dataclass, field
from typing import Any

from rca.config import Settings
from rca.errors import (
    BudgetExceeded,
    DeadlineExceeded,
    LLMError,
    PromptTooLarge,
    RCAError,
    Spent,
)
from rca.llm.gateway import LLMGateway
from rca.schemas.llm import LLMResult, ModelSwitch, Usage
from rca.schemas.web import WebSearch
from rca.tools.registry import ToolRunner

# Failures after which an agent takes its deterministic path instead of failing the run.
FALLBACK_ERRORS = (LLMError, BudgetExceeded, DeadlineExceeded, PromptTooLarge)


@dataclass
class AgentContext:
    """Everything one agent step may use, plus counters the node copies into the run budget."""

    settings: Settings
    tools: ToolRunner
    gateway: LLMGateway | None = None  # None = deterministic only (no-LLM baseline, quota out)
    web: WebSearch | None = None  # None = no web search
    run_id: str | None = None
    step_id: int | None = None
    deadline: float | None = None
    llm_allowance: int = 0  # LLM calls this agent may spend (set by the node from the budget)
    token_allowance: int | None = None  # tokens left in the run budget; None = no token cap
    calls_used: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0
    notes: list[str] = field(default_factory=list)  # why a fallback happened, for the trace
    switches: list[ModelSwitch] = field(default_factory=list)  # models that gave no answer
    used_backup_provider: bool = False  # LLM_MODEL_BACKUP answered at least once

    def can_call(self, calls: int = 1) -> bool:
        """True if a gateway is configured and `calls` more calls fit in the allowance."""
        return self.gateway is not None and self.calls_used + calls <= self.llm_allowance

    def llm(self, agent: str, **kwargs: Any) -> LLMResult:
        """Call the gateway within this agent's allowance and account for what it spent."""
        if not self.can_call():
            raise BudgetExceeded(f"{agent}: no LLM calls left")
        gateway = self.gateway
        if gateway is None:  # can_call() already checked; keeps type checkers happy
            raise BudgetExceeded(f"{agent}: no gateway")
        try:
            result = gateway.generate_structured(
                run_id=self.run_id,
                agent=agent,
                deadline=self.deadline,
                max_calls=self.llm_allowance - self.calls_used,
                max_tokens=self.tokens_left,
                **kwargs,
            )
        except RCAError as exc:  # a failed call that reached the model still costs the run
            if exc.spent is not None:
                self._charge(exc.spent.calls, exc.spent)
            self.switches += exc.switches or []
            raise
        self._charge(max(result.calls, 1), result.usage)
        self.switches += result.switches
        self.used_backup_provider |= result.used_backup_provider
        return result

    @property
    def tokens_used(self) -> int:
        """Tokens this step has spent so far: input, output and thinking."""
        return self.tokens_in + self.tokens_out + self.tokens_thinking

    @property
    def tokens_left(self) -> int | None:
        """Tokens this step may still spend, or None when the run has no token cap."""
        if self.token_allowance is None:
            return None
        return max(0, self.token_allowance - self.tokens_used)

    def _charge(self, calls: int, usage: Usage | Spent) -> None:
        """Add a call's logical calls and tokens to this step's totals."""
        self.calls_used += calls
        self.tokens_in += usage.tokens_in
        self.tokens_out += usage.tokens_out
        self.tokens_thinking += usage.tokens_thinking
