"""The LLM gateway: the only way agents talk to a model (RULES 4).

Every call goes through these steps, in order:

    1. mask PII (second layer) and quarantine instruction-like lines
    2. check the prompt size locally (nothing is sent just to count tokens)
    3. return a cached response if the exact same request was answered before
    4. check that the call fits in the run's token budget (input estimate + output allowance)
    5. check the daily quota and wait for the rate limiter, never past the run deadline
    6. send the request, retrying 429/5xx/timeouts with backoff while the run deadline allows;
       a model that keeps failing is paused and not asked again until the pause is over
    7. validate the answer against the schema; if it is malformed, ask once for a repair,
       which goes through steps 1, 2, 4 and 5 again (the model's own answer is untrusted too)
    8. if the model could not give a valid answer, for any reason, ask the next one: the default
       model, the fallback model, then the backup provider's model if one is set. While another
       model could still answer, retries leave it the time for one request

Every physical request (including failed attempts and cache hits) is recorded in app.llm_calls.
Each model that is given up on is logged as a `model_switch` event with the reason, and
listed in `LLMResult.switches` (or `exc.switches`).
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
from rca.schemas.llm import (
    LLMResult,
    ModelSwitch,
    SwitchReason,
    Thinking,
    ToolDecl,
    ToolRequest,
    Usage,
)
from rca.security.guards import clean_prompt_part, untrusted

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
CHARS_PER_TOKEN = 3.5
RETRYABLE = (LLMRateLimited, LLMTimeout, LLMServerError)
MAX_ATTEMPTS = 3  # first try + 2 retries
# While another model could answer, waiting for this one is worth less: one retry after a 429 or
# a timeout (each costs up to 30 s), and none if the provider asks for a longer wait than this.
MAX_ATTEMPTS_WITH_NEXT = 2
LONG_WAIT_S = 10
SWITCH_REASONS: list[tuple[type[RCAError], SwitchReason]] = [  # a subclass before its parent
    (QuotaExhausted, "daily_quota"),
    (LLMRateLimited, "rate_limit"),
    (LLMTimeout, "timeout"),
    (LLMServerError, "server_error"),
    (LLMModelNotFound, "model_gone"),
    (LLMRequestRejected, "rejected"),
    (LLMPaused, "paused"),
    (LLMBadOutput, "bad_answer"),
    (DeadlineExceeded, "no_time"),
    (PromptTooLarge, "prompt_too_large"),
    (BudgetExceeded, "no_tokens"),
]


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
    """A provider adapter that sends one request (GeminiClient or GroqClient in the app)."""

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
    model; retries and the next model resend the same request and do not count again.
    """

    switches: list[ModelSwitch] = field(default_factory=list)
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
        backup_client: LLMClient | None = None,
    ) -> None:
        """Wire the clients, settings and store; one rate limiter and failure pause per model.

        `backup_client` answers for `llm_model_backup`, the last model asked; None = no backup.
        """
        # In the order they are asked.
        self._clients = {
            model: client for model in (settings.llm_model_default, settings.llm_model_fallback)
        }
        self._backup = settings.llm_model_backup if backup_client else ""
        if backup_client and self._backup:
            self._clients[self._backup] = backup_client
        self._settings = settings
        self._store = store
        self._secret = secret
        self._sleep = sleep  # used only for retry backoff, so tests can skip the waiting
        self._clock = clock
        self._rate_limiters: dict[str, TokenBucket] = {}
        self._quotas: dict[str, DailyQuota] = {}
        for model in self._clients:
            limits = settings.model_limits(model)
            self._rate_limiters[model] = TokenBucket(limits.rpm * settings.llm_rpm_target_fraction)
            self._quotas[model] = DailyQuota(
                limits.rpd,
                settings.llm_rpd_stop_fraction,
                store.requests_today,
                settings.llm_rpd_warn_fraction,
            )
        self._pauses = {
            model: FailurePause(
                settings.llm_pause_after_failures, settings.llm_pause_s, pause_clock
            )
            for model in self._clients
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
        needs 2 calls). On failure, `exc.spent` says what was used anyway and `exc.switches`
        why each model was given up on.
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
            result = self._generate(request, schema, max_calls, max_tokens, prompt_version, ledger)
            result.switches = ledger.switches
            return result
        except RCAError as exc:
            exc.switches = ledger.switches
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
            result = self._interpret(
                response, None, schema, request, model, 1, None, ledger, has_next=False
            )
            result.cached = True
            return result

        self._check_tokens(request, max_tokens, ledger)
        response, result = self._ask_models(request, schema, max_calls, max_tokens, ledger)
        used_model = result.model
        result.used_fallback_model = used_model != model
        result.used_backup_provider = bool(self._backup) and used_model == self._backup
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

    def _ask_models(
        self,
        request: _Request,
        schema: type[T],
        max_calls: int,
        max_tokens: int | None,
        ledger: _Ledger,
    ) -> tuple[RawResponse, LLMResult[T]]:
        """Ask each model in turn until one gives a valid answer; return it raw and validated.

        Every model gets the same prompt, so one that takes over needs nothing from the last.
        """
        failed: list[tuple[str, RCAError]] = []
        refused_by: list[LLMClient] = []  # providers that refused the key or the request
        models = list(self._clients)
        for position, model in enumerate(models):
            if any(self._clients[model] is client for client in refused_by):
                continue
            has_next = any(self._can_answer(other, request) for other in models[position + 1 :])
            try:
                self._check_fits(model, request)
                self._check_tokens(request, max_tokens, ledger)
                self._quotas[model].check(model)
                response, record = self._send(model, request, ledger, has_next)
                result = self._interpret(
                    response,
                    record,
                    schema,
                    request,
                    model,
                    max_calls,
                    max_tokens,
                    ledger,
                    has_next,
                )
            except RCAError as exc:
                failed.append((model, exc))
                # Another model of the same provider would get the same refusal; a model the
                # provider no longer offers says nothing about its others.
                if isinstance(exc, LLMRequestRejected) and not isinstance(exc, LLMModelNotFound):
                    refused_by.append(self._clients[model])
            else:
                self._note_switches(failed, model, request, ledger)
                return response, result
        self._note_switches(failed, "", request, ledger)
        raise _final_error(failed) from None

    def _can_answer(self, model: str, request: _Request) -> bool:
        """True if nothing already known stops `model` from answering this request."""
        return (
            _input_tokens(request) <= self._settings.model_limits(model).max_input_tokens
            and not self._pauses[model].paused
            and not self._quotas[model].exhausted(model)
        )

    def _check_fits(self, model: str, request: _Request) -> None:
        """Refuse a prompt over this model's own cap (the backup provider's is lower)."""
        limit = self._settings.model_limits(model).max_input_tokens
        if _input_tokens(request) > limit:
            raise PromptTooLarge(f"{model}: prompt over {limit} tokens")

    def _note_switches(
        self,
        failed: list[tuple[str, RCAError]],
        answered: str,
        request: _Request,
        ledger: _Ledger,
    ) -> None:
        """Log each model that was given up on, and keep the list for the result."""
        next_models = [*(model for model, _ in failed), answered][1:]
        for (model, error), next_model in zip(failed, next_models, strict=True):
            switch = ModelSwitch(
                from_model=model, to_model=next_model, reason=_switch_reason(error)
            )
            ledger.switches.append(switch)
            log.warning(
                "%s: %s gave no answer (%s); %s",
                request.task,
                model,
                switch.reason,
                f"asked {next_model} next" if next_model else "no model is left to ask",
                extra={
                    "run_id": request.run_id,
                    "fields": {
                        "event": "model_switch",
                        "task": request.task,
                        "agent": request.agent,
                        "error_type": type(error).__name__,
                        **switch.model_dump(),
                    },
                },
            )

    def _send(
        self, model: str, request: _Request, ledger: _Ledger, has_next: bool
    ) -> tuple[RawResponse, LLMCallRecord]:
        """One logical call: physical attempts with backoff until success, limit, pause or
        deadline.

        With `has_next`, retries leave time for one request to the next model. The very first
        request may use that time: it is the best chance of an answer.
        """
        pause = self._pauses[model]
        reserve = self._settings.llm_timeout_s if has_next else 0
        first_reserve = reserve if ledger.sent else 0

        def should_stop(state: RetryCallState) -> bool:
            """Stop after the attempt limit, once the model is paused or the time is up, or when
            the provider asks for a wait that is too long (the next model may still answer).
            """
            if pause.paused:
                return True
            error = state.outcome.exception() if state.outcome else None
            limit = MAX_ATTEMPTS
            if has_next and isinstance(error, (LLMRateLimited, LLMTimeout)):
                limit = MAX_ATTEMPTS_WITH_NEXT
            if isinstance(error, LLMRateLimited) and error.retry_after_s:
                spare = self._spare_s(request.deadline, reserve)
                if has_next and error.retry_after_s > LONG_WAIT_S:
                    return True
                if spare is not None and error.retry_after_s > spare:
                    return True
            return state.attempt_number >= limit or not self._time_left(request.deadline, reserve)

        def backoff_seconds(state: RetryCallState) -> float:
            """Retry-After if given, else exponential with jitter; never past the deadline."""
            error = state.outcome.exception() if state.outcome else None
            if isinstance(error, LLMRateLimited) and error.retry_after_s:
                delay = error.retry_after_s
            else:
                delay = 2**state.attempt_number + random.uniform(0, 1)  # noqa: S311 - jitter
            spare = self._spare_s(request.deadline, reserve)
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
                first = attempt.retry_state.attempt_number == 1
                if not self._time_left(request.deadline, first_reserve if first else reserve):
                    raise DeadlineExceeded(f"{request.task}: run deadline too close")
                if not pause.allow():
                    raise LLMPaused(f"{model}: paused after repeated failures")
                spare = self._spare_s(request.deadline, reserve)
                wait_ms = self._rate_limiters[model].acquire(
                    None if spare is None else max(0.0, spare)
                )
                if wait_ms is None:
                    pause.release()
                    raise DeadlineExceeded(
                        f"{request.task}: rate-limit wait would pass the deadline"
                    )
                record = request.record(model, attempt.retry_state.attempt_number, wait_ms)
                ledger.mark_sent(request.task)
                try:
                    response = self._clients[model].generate(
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

    def _time_left(self, deadline: float | None, reserve_s: float) -> bool:
        """True if one more full request fits before the run deadline, less the reserve."""
        spare = self._spare_s(deadline, reserve_s)
        return spare is None or spare >= 0

    def _spare_s(self, deadline: float | None, reserve_s: float) -> float | None:
        """Seconds that may still pass (waiting) before a full request no longer fits."""
        if deadline is None:
            return None
        return deadline - self._clock() - self._settings.llm_timeout_s - reserve_s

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
        has_next: bool,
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
            if record is None or ledger.spent.calls >= max_calls:
                raise LLMBadOutput(_summarise(error)) from None
            return self._repair(
                response, error, schema, request, model, max_tokens, ledger, has_next
            )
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
        has_next: bool,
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
        self._check_fits(model, repair_request)
        self._check_tokens(repair_request, max_tokens, ledger)
        self._quotas[model].check(model)
        repair_response, record = self._send(model, repair_request, ledger, has_next)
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


def _switch_reason(error: RCAError) -> SwitchReason:
    """The short code for why a model was given up on."""
    return next(
        (reason for kind, reason in SWITCH_REASONS if isinstance(error, kind)), "server_error"
    )


def _final_error(failed: list[tuple[str, RCAError]]) -> RCAError:
    """What to raise when no model answered."""
    problems = "; ".join(f"{model}: {type(error).__name__}: {error}" for model, error in failed)
    if all(isinstance(error, QuotaExhausted) for _, error in failed):
        return QuotaExhausted(problems)
    # A backup that never saw the prompt because of its size does not hide the real problem.
    errors = [error for _, error in failed]
    while len(errors) > 1 and isinstance(errors[-1], PromptTooLarge):
        errors.pop()
    if isinstance(errors[-1], (DeadlineExceeded, LLMBadOutput, PromptTooLarge, BudgetExceeded)):
        return errors[-1]
    return LLMUnavailable(problems)


def _summarise(error: ValidationError) -> str:
    """The first few validation errors, compactly, for the repair prompt and error messages."""
    problems = [{"loc": item["loc"], "msg": item["msg"]} for item in error.errors()[:6]]
    return json.dumps(problems, default=str)
