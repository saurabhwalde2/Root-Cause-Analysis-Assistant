"""The LLM gateway: the only way agents talk to a model (RULES 4).

Every call goes through these steps, in order:

    1. mask PII (second layer) and quarantine instruction-like lines
    2. check the prompt size locally (nothing is sent just to count tokens)
    3. return a cached response if the exact same request was answered before
    4. check the daily quota and wait for the rate limiter
    5. send the request, retrying 429/5xx/timeouts with backoff while the run deadline allows
    6. if the default model keeps failing, try the fallback model
    7. validate the answer against the schema; if it is malformed, ask once for a repair

Every physical request (including failed attempts and cache hits) is recorded in app.llm_calls.
"""

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError
from tenacity import RetryCallState, Retrying, retry_if_exception_type

from rca.config import Settings
from rca.db.repositories import LLMCallRecord
from rca.errors import (
    DeadlineExceeded,
    LLMBadOutput,
    LLMRateLimited,
    LLMRequestRejected,
    LLMServerError,
    LLMTimeout,
    LLMUnavailable,
    PromptTooLarge,
    QuotaExhausted,
)
from rca.llm.cache import cache_key
from rca.llm.gemini_client import RawResponse
from rca.llm.rate_limiter import DailyQuota, TokenBucket
from rca.privacy.masking import mask_text
from rca.schemas.llm import LLMResult, Thinking, Tier, ToolDecl, ToolRequest, Usage
from rca.security.guards import quarantine_text

T = TypeVar("T", bound=BaseModel)
CHARS_PER_TOKEN = 3.5
RETRYABLE = (LLMRateLimited, LLMTimeout, LLMServerError)
MAX_ATTEMPTS_ON_RATE_LIMIT = 4  # first try + 3 retries
MAX_ATTEMPTS_OTHERWISE = 3  # first try + 2 retries


class LLMGateway(Protocol):
    def generate_structured(
        self,
        *,
        task: str,
        system: str,
        user_parts: list[str],
        schema: type[T],
        tools: list[ToolDecl] | None = None,
        tier: Tier = "default",
        thinking: Thinking = "low",
        run_id: str | None = None,
        agent: str | None = None,
        deadline: float | None = None,
        max_calls: int = 2,
        prompt_version: str = "v1",
    ) -> LLMResult[T]: ...


class LLMClient(Protocol):
    def generate(
        self,
        *,
        model: str,
        system: str,
        contents: list[str],
        schema: dict | None,
        thinking: str,
        tools: list[ToolDecl] | None = None,
    ) -> RawResponse: ...


class CallStore(Protocol):
    """Where the gateway records calls, counts today's quota and caches responses."""

    def record_llm_call(self, record: LLMCallRecord) -> None: ...
    def requests_today(self, model: str) -> int: ...
    def cache_get(self, key: str) -> dict | None: ...
    def cache_put(
        self, key: str, model: str, response: dict, tokens_in: int, tokens_out: int
    ) -> None: ...


@dataclass(frozen=True)
class _Request:
    """Everything needed to send (or resend) one prompt."""

    task: str
    system: str
    parts: list[str]
    json_schema: dict | None
    tools: list[ToolDecl] | None
    thinking: str
    deadline: float | None
    run_id: str | None
    agent: str | None

    def record(self, model: str, attempt: int, wait_ms: int) -> LLMCallRecord:
        return LLMCallRecord(
            task=self.task,
            model=model,
            run_id=self.run_id,
            agent_name=self.agent,
            attempt=attempt,
            wait_ms=wait_ms,
        )


def estimate_tokens(*texts: str) -> int:
    """Local token estimate (no API call, so nothing leaves the machine just to count)."""
    return int(sum(len(text) for text in texts) / CHARS_PER_TOKEN) + 1


class GeminiGateway:
    def __init__(
        self,
        client: LLMClient,
        settings: Settings,
        store: CallStore,
        secret: bytes,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._settings = settings
        self._store = store
        self._secret = secret
        self._sleep = sleep  # used only for retry backoff, so tests can skip the waiting
        self._clock = clock
        requests_per_minute = settings.llm_rpm * settings.llm_rpm_target_fraction
        models = {
            settings.llm_model_default,
            settings.llm_model_fallback,
            settings.llm_model_quality,
        }
        self._rate_limiters = {model: TokenBucket(requests_per_minute) for model in models}
        self._quota = DailyQuota(
            settings.llm_rpd, settings.llm_rpd_stop_fraction, store.requests_today
        )
        self.payload_log: list[str] = []  # filled only when LLM_LOG_PAYLOADS=true (tests)

    # ------------------------------------------------------------------ public
    def generate_structured(
        self,
        *,
        task: str,
        system: str,
        user_parts: list[str],
        schema: type[T],
        tools: list[ToolDecl] | None = None,
        tier: Tier = "default",
        thinking: Thinking = "low",
        run_id: str | None = None,
        agent: str | None = None,
        deadline: float | None = None,
        max_calls: int = 2,
        prompt_version: str = "v1",
    ) -> LLMResult[T]:
        """Send one prompt and return a validated answer (or, with `tools`, tool requests).

        `max_calls` is what this call may charge to the run budget: a repair needs 2.
        """
        parts = [self._sanitise(part) for part in user_parts]
        if estimate_tokens(system, *parts) > self._settings.llm_max_input_tokens:
            limit = self._settings.llm_max_input_tokens
            raise PromptTooLarge(f"{task}: prompt over {limit} tokens")
        if self._settings.llm_log_payloads:
            self.payload_log.append("\n".join([system, *parts]))

        request = _Request(
            task=task,
            system=system,
            parts=parts,
            json_schema=None if tools else schema.model_json_schema(),
            tools=tools,
            thinking=thinking,
            deadline=deadline,
            run_id=run_id,
            agent=agent,
        )
        model = self._model_for(tier)
        key = cache_key(
            model=model,
            prompt_version=prompt_version,
            system=system,
            user_parts=parts,
            schema=request.json_schema,
            tools=[tool.model_dump() for tool in tools] if tools else None,
            thinking=thinking,
        )

        cached = self._settings.llm_cache_enabled and self._store.cache_get(key)
        if cached:
            self._store.record_llm_call(LLMCallRecord(task, model, run_id, agent, cached=True))
            response = RawResponse(
                text=cached.get("text"), function_calls=cached.get("function_calls", [])
            )
            result = self._interpret(response, None, schema, request, model, max_calls=1)
            result.cached = True
            return result

        response, used_model, record = self._send_with_fallback(model, request)
        result = self._interpret(response, record, schema, request, used_model, max_calls)
        result.used_fallback_model = used_model != model
        if self._settings.llm_cache_enabled and not result.repaired:
            self._store.cache_put(
                key,
                used_model,
                {
                    "text": response.text,
                    "function_calls": [list(call) for call in response.function_calls],
                },
                response.tokens_in,
                response.tokens_out,
            )
        return result

    # ------------------------------------------------------------------ sending
    def _model_for(self, tier: Tier) -> str:
        if tier == "quality":
            return self._settings.llm_model_quality
        return self._settings.llm_model_default

    def _sanitise(self, part: str) -> str:
        masked, _ = mask_text(part, self._secret)
        clean, _ = quarantine_text(masked)
        return clean

    def _send_with_fallback(
        self, model: str, request: _Request
    ) -> tuple[RawResponse, str, LLMCallRecord]:
        """Try the requested model, then the fallback model; return (response, model, record)."""
        candidates = list(dict.fromkeys([model, self._settings.llm_model_fallback]))
        problems: list[str] = []
        quota_exhausted = 0
        for candidate in candidates:
            try:
                self._quota.check(candidate)
                response, record = self._send(candidate, request)
                return response, candidate, record
            except RETRYABLE as exc:  # retries used up on this model; try the next one
                problems.append(f"{candidate}: {type(exc).__name__}")
            except QuotaExhausted as exc:
                quota_exhausted += 1
                problems.append(str(exc))
            except LLMRequestRejected as exc:  # bad key or bad request: another model won't help
                raise LLMUnavailable(str(exc)) from None
        if quota_exhausted == len(candidates):
            raise QuotaExhausted("; ".join(problems))
        raise LLMUnavailable("; ".join(problems))

    def _send(self, model: str, request: _Request) -> tuple[RawResponse, LLMCallRecord]:
        """One logical call: physical attempts with backoff until success, limit or deadline."""

        def should_stop(state: RetryCallState) -> bool:
            error = state.outcome.exception() if state.outcome else None
            if isinstance(error, LLMRateLimited):
                limit = MAX_ATTEMPTS_ON_RATE_LIMIT
            else:
                limit = MAX_ATTEMPTS_OTHERWISE
            return state.attempt_number >= limit or not self._time_left(request.deadline)

        def backoff_seconds(state: RetryCallState) -> float:
            error = state.outcome.exception() if state.outcome else None
            if isinstance(error, LLMRateLimited) and error.retry_after_s:
                return error.retry_after_s
            return 2**state.attempt_number + random.uniform(0, 1)  # noqa: S311 (jitter)

        retrying = Retrying(
            stop=should_stop,
            wait=backoff_seconds,
            retry=retry_if_exception_type(RETRYABLE),
            sleep=self._sleep,
            reraise=True,
        )
        for attempt in retrying:
            with attempt:
                if not self._time_left(request.deadline):
                    raise DeadlineExceeded(f"{request.task}: run deadline too close")
                wait_ms = self._rate_limiters[model].acquire()
                record = request.record(model, attempt.retry_state.attempt_number, wait_ms)
                try:
                    response = self._client.generate(
                        model=model,
                        system=request.system,
                        contents=request.parts,
                        schema=request.json_schema,
                        thinking=request.thinking,
                        tools=request.tools,
                    )
                except Exception as exc:  # record the failed attempt, then let tenacity decide
                    record.error = type(exc).__name__
                    self._store.record_llm_call(record)
                    raise
                record.tokens_in, record.tokens_out = response.tokens_in, response.tokens_out
                record.tokens_thinking = response.tokens_thinking
                record.latency_ms = response.latency_ms
                return response, record
        raise LLMUnavailable("retry loop ended without a result")  # pragma: no cover

    def _time_left(self, deadline: float | None) -> bool:
        """True if at least one more full request fits before the run deadline."""
        return deadline is None or deadline - self._clock() >= self._settings.llm_timeout_s

    # ------------------------------------------------------------------ answers
    def _interpret(
        self,
        response: RawResponse,
        record: LLMCallRecord | None,
        schema: type[T],
        request: _Request,
        model: str,
        max_calls: int,
    ) -> LLMResult[T]:
        """Turn a raw response into tool requests or a validated object (repairing once)."""
        usage = Usage(
            tokens_in=response.tokens_in,
            tokens_out=response.tokens_out,
            tokens_thinking=response.tokens_thinking,
        )
        if request.tools:
            requests = [ToolRequest(name=name, args=args) for name, args in response.function_calls]
            self._record_outcome(record, valid=True)
            return LLMResult[schema](tool_requests=requests, usage=usage, model=model, calls=1)
        try:
            data = schema.model_validate_json(response.text or "")
        except ValidationError as error:
            self._record_outcome(record, valid=False)
            if record is None or max_calls < 2:
                raise LLMBadOutput(_summarise(error)) from None
            return self._repair(response, error, schema, request, model, usage)
        self._record_outcome(record, valid=True)
        return LLMResult[schema](data=data, usage=usage, model=model, calls=1)

    def _repair(
        self,
        response: RawResponse,
        error: ValidationError,
        schema: type[T],
        request: _Request,
        model: str,
        first_usage: Usage,
    ) -> LLMResult[T]:
        """Show the model its malformed answer and the validation errors; accept one fix."""
        instruction = (
            "Your previous answer did not match the required JSON schema.\n"
            f"Validation errors: {_summarise(error)}\n"
            f"Previous answer:\n{(response.text or '')[:3000]}\n"
            "Return only the corrected JSON."
        )
        repair_request = replace(
            request, task=f"{request.task}.repair", parts=[*request.parts, instruction]
        )
        repair_response, record = self._send(model, repair_request)
        try:
            data = schema.model_validate_json(repair_response.text or "")
        except ValidationError as second_error:
            self._record_outcome(record, valid=False, repaired=True)
            raise LLMBadOutput(_summarise(second_error)) from None
        self._record_outcome(record, valid=True, repaired=True)
        total = Usage(
            tokens_in=first_usage.tokens_in + repair_response.tokens_in,
            tokens_out=first_usage.tokens_out + repair_response.tokens_out,
            tokens_thinking=first_usage.tokens_thinking + repair_response.tokens_thinking,
        )
        return LLMResult[schema](data=data, usage=total, model=model, calls=2, repaired=True)

    def _record_outcome(
        self, record: LLMCallRecord | None, valid: bool, repaired: bool = False
    ) -> None:
        if record is not None:
            record.valid_first_try, record.repaired = valid, repaired
            self._store.record_llm_call(record)


def _summarise(error: ValidationError) -> str:
    """The first few validation errors, compactly, for the repair prompt and error messages."""
    problems = [{"loc": item["loc"], "msg": item["msg"]} for item in error.errors()[:6]]
    return json.dumps(problems, default=str)
