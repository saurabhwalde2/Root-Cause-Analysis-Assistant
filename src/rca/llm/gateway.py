"""The LLM gateway: the only way agents talk to a model (RULES 4).

Every call goes through these steps, in order:

    1. mask PII (second layer) and quarantine instruction-like lines
    2. check the prompt size locally (nothing is sent just to count tokens)
    3. return a cached response if the exact same request was answered before
    4. check that the call fits in the run's token budget (input estimate + output allowance)
    5. check the daily quota and wait for the rate limiter, never past the run deadline
    6. send the request, retrying 429/5xx/timeouts with backoff while the run deadline allows;
       a model that keeps failing is paused and not asked again until the pause is over
    7. if the default model keeps failing or is paused, try the fallback model
    8. validate the answer against the schema; if it is malformed, ask once for a repair,
       which goes through steps 1, 2, 4 and 5 again (the model's own answer is untrusted too)

Every physical request (including failed attempts and cache hits) is recorded in app.llm_calls.
A call that fails after reaching the model carries what it used in `exc.spent`, so the run
budget is charged for it as well.
"""

import json
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError
from tenacity import RetryCallState, Retrying, retry_if_exception_type

from rca.config import Settings
from rca.db.repositories import LLMCallRecord
from rca.errors import (
    BudgetExceeded,
    DeadlineExceeded,
    LLMBadOutput,
    LLMModelNotFound,
    LLMPaused,
    LLMRateLimited,
    LLMRequestRejected,
    LLMServerError,
    LLMTimeout,
    LLMUnavailable,
    PromptTooLarge,
    QuotaExhausted,
    RCAError,
    Spent,
)
from rca.llm.cache import cache_key
from rca.llm.gemini_client import RawResponse
from rca.llm.rate_limiter import DailyQuota, FailurePause, TokenBucket
from rca.privacy.masking import mask_text
from rca.schemas.llm import LLMResult, Thinking, ToolDecl, ToolRequest, Usage
from rca.security.guards import clean_prompt_part, untrusted

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
CHARS_PER_TOKEN = 3.5
RETRYABLE = (LLMRateLimited, LLMTimeout, LLMServerError)
MAX_ATTEMPTS_ON_RATE_LIMIT = 4  # first try + 3 retries
MAX_ATTEMPTS_OTHERWISE = 3  # first try + 2 retries


class LLMGateway(Protocol):
    """The port agents call; GeminiGateway in the app, fakes in tests."""

    def generate_structured(
        self,
        *,
        task: str,
        system: str,
        user_parts: list[str],
        schema: type[T],
        tools: list[ToolDecl] | None = None,
        thinking: Thinking = "low",
        run_id: str | None = None,
        agent: str | None = None,
        deadline: float | None = None,
        max_calls: int = 2,
        max_tokens: int | None = None,
        prompt_version: str = "v1",
    ) -> LLMResult[T]:
        """Send one prompt and return a validated answer."""


class LLMClient(Protocol):
    """A provider adapter that sends one request (GeminiClient in the app)."""

    def generate(
        self,
        *,
        model: str,
        system: str,
        contents: list[str],
        schema: dict | None,
        thinking: str,
        tools: list[ToolDecl] | None = None,
    ) -> RawResponse:
        """One request to `model`; raises rca.errors types on failure."""


class CallStore(Protocol):
    """Where the gateway records calls, counts today's quota and caches responses."""

    def record_llm_call(self, record: LLMCallRecord) -> None:
        """Record one request or cache hit."""

    def requests_today(self, model: str) -> int:
        """Requests sent to `model` on the current quota day."""

    def cache_get(self, key: str) -> dict | None:
        """A cached response, or None."""

    def cache_put(
        self, key: str, model: str, response: dict, tokens_in: int, tokens_out: int
    ) -> None:
        """Store a response."""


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
        """A fresh app.llm_calls record for one attempt of this request."""
        return LLMCallRecord(
            task=self.task,
            model=model,
            run_id=self.run_id,
            agent_name=self.agent,
            attempt=attempt,
            wait_ms=wait_ms,
        )


@dataclass
class _Ledger:
    """What one generate_structured call has used so far, across retries, fallback and repair.

    A logical request (the first prompt, or the repair) counts once when it first reaches a
    model; retries and the fallback model resend the same request and do not count again.
    """

    sent: set[str] = field(default_factory=set)
    spent: Spent = field(default_factory=Spent)

    def mark_sent(self, task: str) -> None:
        """Count a logical request the first time it reaches a model."""
        self.sent.add(task)
        self.spent.calls = len(self.sent)

    def add_usage(self, response: RawResponse) -> None:
        """Add a response's tokens."""
        self.spent.tokens_in += response.tokens_in
        self.spent.tokens_out += response.tokens_out
        self.spent.tokens_thinking += response.tokens_thinking

    def usage(self) -> Usage:
        """The tokens so far as a Usage."""
        return Usage(
            tokens_in=self.spent.tokens_in,
            tokens_out=self.spent.tokens_out,
            tokens_thinking=self.spent.tokens_thinking,
        )


def estimate_tokens(*texts: str) -> int:
    """Local token estimate (no API call, so nothing leaves the machine just to count)."""
    return int(sum(len(text) for text in texts) / CHARS_PER_TOKEN) + 1


def _input_tokens(request: _Request) -> int:
    """Estimated input tokens of a request: its prompt text, plus the response schema and tool
    declarations, which are sent with it and count against the same limits."""
    sent_with_it = []
    if request.json_schema is not None:
        sent_with_it.append(json.dumps(request.json_schema))
    if request.tools:
        sent_with_it.append(json.dumps([tool.model_dump() for tool in request.tools]))
    return estimate_tokens(request.system, *request.parts, *sent_with_it)


class GeminiGateway:
    """The gateway: masking, limits, cache, retries, fallback and validation."""

    def __init__(
        self,
        client: LLMClient,
        settings: Settings,
        store: CallStore,
        secret: bytes,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        pause_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Wire the client, settings and store; one rate limiter and failure pause per model."""
        self._client = client
        self._settings = settings
        self._store = store
        self._secret = secret
        self._sleep = sleep  # used only for retry backoff, so tests can skip the waiting
        self._clock = clock
        requests_per_minute = settings.llm_rpm * settings.llm_rpm_target_fraction
        models = {settings.llm_model_default, settings.llm_model_fallback}
        self._rate_limiters = {model: TokenBucket(requests_per_minute) for model in models}
        self._quota = DailyQuota(
            settings.llm_rpd,
            settings.llm_rpd_stop_fraction,
            store.requests_today,
            settings.llm_rpd_warn_fraction,
        )
        self._pauses = {
            model: FailurePause(
                settings.llm_pause_after_failures, settings.llm_pause_s, pause_clock
            )
            for model in models
        }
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
        thinking: Thinking = "low",
        run_id: str | None = None,
        agent: str | None = None,
        deadline: float | None = None,
        max_calls: int = 2,
        max_tokens: int | None = None,
        prompt_version: str = "v1",
    ) -> LLMResult[T]:
        """Send one prompt and return a validated answer (or, with `tools`, tool requests).

        `max_calls` and `max_tokens` are what this call may charge to the run budget (a repair
        needs 2 calls). On failure, `exc.spent` says what was used anyway.
        """
        ledger = _Ledger()
        request = _Request(
            task=task,
            system=system,
            parts=[self._sanitise(part) for part in user_parts],
            json_schema=None if tools else schema.model_json_schema(),
            tools=tools,
            thinking=thinking,
            deadline=deadline,
            run_id=run_id,
            agent=agent,
        )
        try:
            return self._generate(request, schema, max_calls, max_tokens, prompt_version, ledger)
        except RCAError as exc:
            if ledger.spent.calls:
                exc.spent = ledger.spent
            raise

    def _generate(
        self,
        request: _Request,
        schema: type[T],
        max_calls: int,
        max_tokens: int | None,
        prompt_version: str,
        ledger: _Ledger,
    ) -> LLMResult[T]:
        """Everything after masking, for one logical request."""
        self._check_prompt(request)
        model = self._settings.llm_model_default
        key = cache_key(
            model=model,
            prompt_version=prompt_version,
            system=request.system,
            user_parts=request.parts,
            schema=request.json_schema,
            tools=[tool.model_dump() for tool in request.tools] if request.tools else None,
            thinking=request.thinking,
        )

        cached = self._settings.llm_cache_enabled and self._store.cache_get(key)
        if cached:
            self._store.record_llm_call(
                LLMCallRecord(request.task, model, request.run_id, request.agent, cached=True)
            )
            response = RawResponse(
                text=cached.get("text"), function_calls=cached.get("function_calls", [])
            )
            result = self._interpret(response, None, schema, request, model, 1, None, ledger)
            result.cached = True
            return result

        self._check_tokens(request, max_tokens, ledger)
        response, used_model, record = self._send_with_fallback(model, request, ledger)
        result = self._interpret(
            response, record, schema, request, used_model, max_calls, max_tokens, ledger
        )
        result.used_fallback_model = used_model != model
        # The key names the requested model, so a fallback model's answer is not stored under
        # it: a later hit would be recorded as the requested model's answer.
        if self._settings.llm_cache_enabled and not result.repaired and used_model == model:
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

    # ------------------------------------------------------------------ checks
    def _check_prompt(self, request: _Request) -> None:
        """Refuse a prompt over the per-prompt cap; keep a copy of it when payload logging is on."""
        limit = self._settings.llm_max_input_tokens
        if _input_tokens(request) > limit:
            raise PromptTooLarge(f"{request.task}: prompt over {limit} tokens")
        if self._settings.llm_log_payloads:
            self.payload_log.append("\n".join([request.system, *request.parts]))

    def _check_tokens(self, request: _Request, max_tokens: int | None, ledger: _Ledger) -> None:
        """Refuse a request whose input estimate plus output allowance exceeds the tokens left."""
        if max_tokens is None:
            return
        left = max_tokens - ledger.spent.tokens
        needed = _input_tokens(request) + self._settings.llm_output_allowance_tokens
        if needed > left:
            raise BudgetExceeded(f"{request.task}: needs ~{needed} tokens, {left} left in the run")

    # ------------------------------------------------------------------ sending
    def _sanitise(self, part: str) -> str:
        """Mask PII and quarantine instruction-like lines in one prompt part."""
        masked, _ = mask_text(part, self._secret)
        return clean_prompt_part(masked)

    def _send_with_fallback(
        self, model: str, request: _Request, ledger: _Ledger
    ) -> tuple[RawResponse, str, LLMCallRecord]:
        """Try the requested model, then the fallback model; return (response, model, record)."""
        candidates = list(dict.fromkeys([model, self._settings.llm_model_fallback]))
        problems: list[str] = []
        quota_exhausted = 0
        for candidate in candidates:
            try:
                self._quota.check(candidate)
                response, record = self._send(candidate, request, ledger)
                return response, candidate, record
            except RETRYABLE as exc:  # retries used up on this model; try the next one
                problems.append(f"{candidate}: {type(exc).__name__}")
            except (LLMPaused, LLMModelNotFound) as exc:
                problems.append(str(exc))
            except QuotaExhausted as exc:
                quota_exhausted += 1
                problems.append(str(exc))
            except LLMRequestRejected as exc:  # bad key or bad request: another model won't help
                raise LLMUnavailable(str(exc)) from None
        if quota_exhausted == len(candidates):
            raise QuotaExhausted("; ".join(problems))
        raise LLMUnavailable("; ".join(problems))

    def _send(
        self, model: str, request: _Request, ledger: _Ledger
    ) -> tuple[RawResponse, LLMCallRecord]:
        """One logical call: physical attempts with backoff until success, limit, pause or
        deadline."""
        pause = self._pauses[model]

        def should_stop(state: RetryCallState) -> bool:
            """Stop after the attempt limit, once the model is paused or the deadline is near, or
            when the provider asks for a wait that would pass the deadline (the fallback model may
            still answer).
            """
            if pause.paused:
                return True
            error = state.outcome.exception() if state.outcome else None
            if isinstance(error, LLMRateLimited):
                limit = MAX_ATTEMPTS_ON_RATE_LIMIT
                spare = self._spare_s(request.deadline)
                if error.retry_after_s and spare is not None and error.retry_after_s > spare:
                    return True
            else:
                limit = MAX_ATTEMPTS_OTHERWISE
            return state.attempt_number >= limit or not self._time_left(request.deadline)

        def backoff_seconds(state: RetryCallState) -> float:
            """Retry-After if given, else exponential with jitter; never past the deadline."""
            error = state.outcome.exception() if state.outcome else None
            if isinstance(error, LLMRateLimited) and error.retry_after_s:
                delay = error.retry_after_s
            else:
                delay = 2**state.attempt_number + random.uniform(0, 1)  # noqa: S311 - jitter
            spare = self._spare_s(request.deadline)
            return delay if spare is None else max(0.0, min(delay, spare))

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
                if not pause.allow():
                    raise LLMPaused(f"{model}: paused after repeated failures")
                wait_ms = self._rate_limiters[model].acquire(self._spare_s(request.deadline))
                if wait_ms is None:
                    pause.release()
                    raise DeadlineExceeded(
                        f"{request.task}: rate-limit wait would pass the deadline"
                    )
                record = request.record(model, attempt.retry_state.attempt_number, wait_ms)
                ledger.mark_sent(request.task)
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
                    if not isinstance(exc, RETRYABLE):
                        pause.release()
                    elif pause.failed():
                        log.warning(
                            "%s: paused for %d s after repeated failures (last: %s)",
                            model,
                            self._settings.llm_pause_s,
                            type(exc).__name__,
                            extra={"run_id": request.run_id},
                        )
                    record.error = type(exc).__name__
                    self._store.record_llm_call(record)
                    raise
                if pause.succeeded():
                    log.warning("%s: answering again", model, extra={"run_id": request.run_id})
                record.tokens_in, record.tokens_out = response.tokens_in, response.tokens_out
                record.tokens_thinking = response.tokens_thinking
                record.latency_ms = response.latency_ms
                ledger.add_usage(response)
                return response, record
        raise LLMUnavailable("retry loop ended without a result")  # pragma: no cover

    def _time_left(self, deadline: float | None) -> bool:
        """True if at least one more full request fits before the run deadline."""
        spare = self._spare_s(deadline)
        return spare is None or spare >= 0

    def _spare_s(self, deadline: float | None) -> float | None:
        """Seconds that may still pass (waiting) before a full request no longer fits."""
        if deadline is None:
            return None
        return deadline - self._clock() - self._settings.llm_timeout_s

    # ------------------------------------------------------------------ answers
    def _interpret(
        self,
        response: RawResponse,
        record: LLMCallRecord | None,
        schema: type[T],
        request: _Request,
        model: str,
        max_calls: int,
        max_tokens: int | None,
        ledger: _Ledger,
    ) -> LLMResult[T]:
        """Turn a raw response into tool requests or a validated object (repairing once)."""
        calls = max(ledger.spent.calls, 1)  # a cache hit still counts as one logical call
        if request.tools:
            requests = [ToolRequest(name=name, args=args) for name, args in response.function_calls]
            self._record_outcome(record, valid=True)
            return LLMResult[schema](
                tool_requests=requests, usage=ledger.usage(), model=model, calls=calls
            )
        try:
            data = schema.model_validate_json(response.text or "")
        except ValidationError as error:
            self._record_outcome(record, valid=False)
            if record is None or max_calls < 2:
                raise LLMBadOutput(_summarise(error)) from None
            return self._repair(response, error, schema, request, model, max_tokens, ledger)
        self._record_outcome(record, valid=True)
        return LLMResult[schema](data=data, usage=ledger.usage(), model=model, calls=calls)

    def _repair(
        self,
        response: RawResponse,
        error: ValidationError,
        schema: type[T],
        request: _Request,
        model: str,
        max_tokens: int | None,
        ledger: _Ledger,
    ) -> LLMResult[T]:
        """Show the model its malformed answer and the validation errors; accept one fix.

        The repair is a new prompt, so it passes the same checks as the first one: the echoed
        answer is masked and quarantined, and the size, token budget and daily quota are checked.
        """
        previous = self._sanitise(untrusted("previous_answer", (response.text or "")[:3000]))
        instruction = (
            "Your previous answer did not match the required JSON schema.\n"
            f"Validation errors: {_summarise(error)}\n"
            f"Previous answer:\n{previous}\n"
            "Return only the corrected JSON."
        )
        repair_request = replace(
            request, task=f"{request.task}.repair", parts=[*request.parts, instruction]
        )
        self._check_prompt(repair_request)
        self._check_tokens(repair_request, max_tokens, ledger)
        self._quota.check(model)
        repair_response, record = self._send(model, repair_request, ledger)
        try:
            data = schema.model_validate_json(repair_response.text or "")
        except ValidationError as second_error:
            self._record_outcome(record, valid=False, repaired=True)
            raise LLMBadOutput(_summarise(second_error)) from None
        self._record_outcome(record, valid=True, repaired=True)
        return LLMResult[schema](
            data=data, usage=ledger.usage(), model=model, calls=ledger.spent.calls, repaired=True
        )

    def _record_outcome(
        self, record: LLMCallRecord | None, valid: bool, repaired: bool = False
    ) -> None:
        """Write the attempt's record with its validation outcome."""
        if record is not None:
            record.valid_first_try, record.repaired = valid, repaired
            self._store.record_llm_call(record)


def _summarise(error: ValidationError) -> str:
    """The first few validation errors, compactly, for the repair prompt and error messages."""
    problems = [{"loc": item["loc"], "msg": item["msg"]} for item in error.errors()[:6]]
    return json.dumps(problems, default=str)
