"""Domain exceptions (contracts layer: importable everywhere, imports nothing).

Raised inside capabilities and adapters; caught only at node boundaries (RULES 22).
"""

from dataclasses import dataclass


@dataclass
class Spent:
    """What a failed LLM call still used up: logical calls and tokens (charged to the run)."""

    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0

    @property
    def tokens(self) -> int:
        """Input, output and thinking tokens together."""
        return self.tokens_in + self.tokens_out + self.tokens_thinking


class RCAError(Exception):
    """Base class for expected, handled failures."""

    spent: Spent | None = None  # set by the gateway when a call fails after reaching the model
    switches: list | None = None  # set by the gateway: which models were tried, and why they failed


class ToolError(RCAError):
    """A tool call was refused or failed."""


class WebSearchError(RCAError):
    """The web search service refused, failed or gave an unreadable answer."""


class BudgetExceeded(RCAError):
    """The run has no LLM calls or tokens left for this step."""


class DeadlineExceeded(RCAError):
    """Not enough time left in the run for another LLM attempt."""


class PromptTooLarge(RCAError):
    """The prompt is over the per-prompt input-token cap."""


class LLMError(RCAError):
    """Base for LLM failures."""


class QuotaExhausted(LLMError):
    """The daily request quota has reached its stop fraction."""


class LLMPaused(LLMError):
    """The model failed several times in a row and is being left alone for a while."""


class LLMRateLimited(LLMError):
    """429 from the provider; `retry_after_s` when it says how long to wait."""

    def __init__(self, message: str, retry_after_s: float | None = None) -> None:
        """Keep the provider's Retry-After value, if it sent one."""
        super().__init__(message)
        self.retry_after_s = retry_after_s


class LLMTimeout(LLMError):
    """The request timed out."""


class LLMServerError(LLMError):
    """5xx from the provider."""


class LLMRequestRejected(LLMError):
    """4xx other than 429 (bad key, bad request): retrying will not help."""


class LLMModelNotFound(LLMRequestRejected):
    """404: the provider does not offer this model (any more); another model may work."""


class LLMBadOutput(LLMError):
    """The model's output failed schema validation, even after the repair attempt."""


class LLMUnavailable(LLMError):
    """All attempts, including the fallback model, failed."""
