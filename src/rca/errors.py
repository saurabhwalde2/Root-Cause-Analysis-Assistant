"""Domain exceptions (contracts layer: importable everywhere, imports nothing).

Raised inside capabilities and adapters; caught only at node boundaries (RULES 22).
"""


class RCAError(Exception):
    """Base class for expected, handled failures."""


class ToolError(RCAError):
    """A tool call was refused or failed."""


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


class LLMRateLimited(LLMError):
    def __init__(self, message: str, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class LLMTimeout(LLMError):
    """The request timed out."""


class LLMServerError(LLMError):
    """5xx from the provider."""


class LLMRequestRejected(LLMError):
    """4xx other than 429 (bad key, bad request): retrying will not help."""


class LLMBadOutput(LLMError):
    """The model's output failed schema validation, even after the repair attempt."""


class LLMUnavailable(LLMError):
    """All attempts, including the fallback model, failed."""
