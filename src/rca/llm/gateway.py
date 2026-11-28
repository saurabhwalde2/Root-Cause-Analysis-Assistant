"""The LLM gateway: the only way agents talk to a model (RULES 4).

Order of operations for every call:
    mask (second layer) -> quarantine -> input-size check -> cache -> daily quota ->
    rate limit -> request with retries inside the run deadline -> fallback model ->
    schema validation -> one repair call -> record every physical request.
"""

import json
import logging
import random
import time
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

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

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
CHARS_PER_TOKEN = 3.5
RETRYABLE = (LLMRateLimited, LLMTimeout, LLMServerError)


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
    def record_llm_call(self, r: LLMCallRecord) -> None: ...
    def requests_today(self, model: str) -> int: ...
    def cache_get(self, key: str) -> dict | None: ...
    def cache_put(self, key: str, model: str, response: dict, tin: int, tout: int) -> None: ...


def estimate_tokens(*texts: str) -> int:
    """Local estimate (no API call, so nothing leaves the machine just to count)."""
    return int(sum(len(t) for t in texts) / CHARS_PER_TOKEN) + 1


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
        self._s = settings
        self._store = store
        self._secret = secret
        self._sleep = sleep
        self._clock = clock
        rpm = settings.llm_rpm * settings.llm_rpm_target_fraction
        self._buckets = {
            m: TokenBucket(rpm)  # real time; `sleep` is only for retry backoff
            for m in {
                settings.llm_model_default,
                settings.llm_model_fallback,
                settings.llm_model_quality,
            }
        }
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
        parts = [self._prepare(p) for p in user_parts]
        if estimate_tokens(system, *parts) > self._s.llm_max_input_tokens:
            raise PromptTooLarge(f"{task}: prompt over {self._s.llm_max_input_tokens} tokens")
        if self._s.llm_log_payloads:
            self.payload_log.append("\n".join([system, *parts]))
        model = self._s.llm_model_quality if tier == "quality" else self._s.llm_model_default
        json_schema = None if tools else schema.model_json_schema()
        ctx = {"task": task, "run_id": run_id, "agent_name": agent}

        key = cache_key(
            model=model,
            prompt_version=prompt_version,
            system=system,
            user_parts=parts,
            schema=json_schema,
            tools=[t.model_dump() for t in tools] if tools else None,
            thinking=thinking,
        )
        if self._s.llm_cache_enabled and (hit := self._store.cache_get(key)) is not None:
            self._store.record_llm_call(LLMCallRecord(model=model, cached=True, **ctx))
            raw = RawResponse(text=hit.get("text"), function_calls=hit.get("function_calls", []))
            result = self._parse(raw, None, schema, tools, model)
            result.cached = True
            result.calls = 1
            return result

        raw, used_model, record = self._call_with_fallback(
            model, system, parts, json_schema, thinking, tools, deadline, ctx
        )
        result = self._parse(
            raw,
            record,
            schema,
            tools,
            used_model,
            max_calls,
            (system, parts, json_schema, thinking, deadline, ctx),
        )
        result.used_fallback_model = used_model != model
        if self._s.llm_cache_enabled and not result.repaired:
            self._store.cache_put(
                key,
                used_model,
                {"text": raw.text, "function_calls": [list(c) for c in raw.function_calls]},
                raw.tokens_in,
                raw.tokens_out,
            )
        return result

    # ------------------------------------------------------------------ internals
    def _prepare(self, part: str) -> str:
        masked, _ = mask_text(part, self._secret)
        clean, _ = quarantine_text(masked)
        return clean

    def _call_with_fallback(
        self,
        model: str,
        system: str,
        parts: list[str],
        schema: dict | None,
        thinking: str,
        tools: list[ToolDecl] | None,
        deadline: float | None,
        ctx: dict,
    ) -> tuple[RawResponse, str, LLMCallRecord]:
        candidates = list(dict.fromkeys([model, self._s.llm_model_fallback]))
        errors: list[str] = []
        quota_hits = 0
        for candidate in candidates:
            try:
                self._quota.check(candidate)
                raw, record = self._call(
                    candidate, system, parts, schema, thinking, tools, deadline, ctx
                )
                return raw, candidate, record
            except RETRYABLE as exc:  # retries exhausted on this model; try the fallback
                errors.append(f"{candidate}: {type(exc).__name__}")
            except QuotaExhausted as exc:
                quota_hits += 1
                errors.append(str(exc))
            except LLMRequestRejected as exc:  # bad key / bad request: a fallback won't help
                raise LLMUnavailable(str(exc)) from None
        if quota_hits == len(candidates):
            raise QuotaExhausted("; ".join(errors))
        raise LLMUnavailable("; ".join(errors))

    def _call(
        self,
        model: str,
        system: str,
        parts: list[str],
        schema: dict | None,
        thinking: str,
        tools: list[ToolDecl] | None,
        deadline: float | None,
        ctx: dict,
    ) -> tuple[RawResponse, LLMCallRecord]:
        """One logical call: physical attempts with backoff until success, limit or deadline."""

        def stop(state: RetryCallState) -> bool:
            exc = state.outcome.exception() if state.outcome else None
            limit = 4 if isinstance(exc, LLMRateLimited) else 3
            return state.attempt_number >= limit or not self._time_left(deadline)

        def wait(state: RetryCallState) -> float:
            exc = state.outcome.exception() if state.outcome else None
            if isinstance(exc, LLMRateLimited) and exc.retry_after_s:
                return exc.retry_after_s
            return 2**state.attempt_number + random.uniform(0, 1)  # noqa: S311 (jitter)

        for attempt in Retrying(
            stop=stop,
            wait=wait,
            reraise=True,
            sleep=self._sleep,
            retry=retry_if_exception_type(RETRYABLE),
        ):
            with attempt:
                if not self._time_left(deadline):
                    raise DeadlineExceeded(f"{ctx['task']}: run deadline too close")
                record = LLMCallRecord(
                    model=model,
                    attempt=attempt.retry_state.attempt_number,
                    wait_ms=self._buckets[model].acquire(),
                    **ctx,
                )
                try:
                    raw = self._client.generate(
                        model=model,
                        system=system,
                        contents=parts,
                        schema=schema,
                        thinking=thinking,
                        tools=tools,
                    )
                except Exception as exc:  # record the failed attempt, then let tenacity decide
                    record.error = type(exc).__name__
                    self._store.record_llm_call(record)
                    raise
                record.tokens_in, record.tokens_out = raw.tokens_in, raw.tokens_out
                record.tokens_thinking, record.latency_ms = raw.tokens_thinking, raw.latency_ms
                return raw, record
        raise LLMUnavailable("unreachable")  # pragma: no cover

    def _time_left(self, deadline: float | None) -> bool:
        return deadline is None or deadline - self._clock() >= self._s.llm_timeout_s

    def _parse(
        self,
        raw: RawResponse,
        record: LLMCallRecord | None,
        schema: type[T],
        tools: list[ToolDecl] | None,
        model: str,
        max_calls: int = 1,
        retry: tuple | None = None,
    ) -> LLMResult[T]:
        usage = Usage(
            tokens_in=raw.tokens_in, tokens_out=raw.tokens_out, tokens_thinking=raw.tokens_thinking
        )
        if tools:
            reqs = [ToolRequest(name=n, args=a) for n, a in raw.function_calls]
            self._finish(record, valid=True)
            return LLMResult[schema](tool_requests=reqs, usage=usage, model=model, calls=1)
        try:
            data = schema.model_validate_json(raw.text or "")
        except ValidationError as exc:
            self._finish(record, valid=False)
            if retry is None or max_calls < 2:
                raise LLMBadOutput(_short(exc)) from None
            return self._repair(raw, exc, schema, model, usage, retry)
        self._finish(record, valid=True)
        return LLMResult[schema](data=data, usage=usage, model=model, calls=1)

    def _finish(self, record: LLMCallRecord | None, valid: bool, repaired: bool = False) -> None:
        if record is not None:
            record.valid_first_try, record.repaired = valid, repaired
            self._store.record_llm_call(record)

    def _repair(
        self,
        raw: RawResponse,
        exc: ValidationError,
        schema: type[T],
        model: str,
        usage: Usage,
        retry: tuple,
    ) -> LLMResult[T]:
        system, parts, json_schema, thinking, deadline, ctx = retry
        fix = (
            "Your previous answer did not match the required JSON schema.\n"
            f"Validation errors: {_short(exc)}\n"
            f"Previous answer:\n{(raw.text or '')[:3000]}\n"
            "Return only the corrected JSON."
        )
        ctx = {**ctx, "task": f"{ctx['task']}.repair"}
        raw2, record = self._call(
            model, system, [*parts, fix], json_schema, thinking, None, deadline, ctx
        )
        try:
            data = schema.model_validate_json(raw2.text or "")
        except ValidationError as exc2:
            self._finish(record, valid=False, repaired=True)
            raise LLMBadOutput(_short(exc2)) from None
        self._finish(record, valid=True, repaired=True)
        total = Usage(
            tokens_in=usage.tokens_in + raw2.tokens_in,
            tokens_out=usage.tokens_out + raw2.tokens_out,
            tokens_thinking=usage.tokens_thinking + raw2.tokens_thinking,
        )
        return LLMResult[schema](data=data, usage=total, model=model, calls=2, repaired=True)


def _short(exc: ValidationError) -> str:
    return json.dumps([{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()[:6]], default=str)


def describe(result: LLMResult[Any]) -> dict[str, Any]:
    """Small summary for step logs."""
    return {
        "model": result.model,
        "cached": result.cached,
        "calls": result.calls,
        "repaired": result.repaired,
        "fallback": result.used_fallback_model,
    }
