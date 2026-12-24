"""Groq adapter for LLM_MODEL_BACKUP, over Groq's OpenAI-style REST API.

Same contract as gemini_client: one stateless request, and failures become rca.errors types.
Messages never quote Groq's error text, which could repeat part of the prompt.
"""

import json
import time
from typing import Any

import httpx

from rca.errors import (
    LLMBadOutput,
    LLMModelNotFound,
    LLMRateLimited,
    LLMRequestRejected,
    LLMServerError,
    LLMTimeout,
)
from rca.llm.gemini_client import RawResponse
from rca.schemas.llm import ToolDecl

URL = "https://api.groq.com/openai/v1/chat/completions"
_EFFORT = {"minimal": "low", "low": "low", "medium": "medium", "high": "high"}


class GroqClient:
    """Groq's chat completions behind the LLMClient port."""

    def __init__(
        self, api_key: str, timeout_s: int, transport: httpx.BaseTransport | None = None
    ) -> None:
        """Create the HTTP client with a per-request timeout; tests pass a `transport`."""
        self._http = httpx.Client(
            headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout_s, transport=transport
        )

    def generate(
        self,
        *,
        model: str,
        system: str,
        contents: list[str],
        schema: dict[str, Any] | None,
        thinking: str,
        tools: list[ToolDecl] | None = None,
    ) -> RawResponse:
        """One chat completion. Temperature/top_p are left at the model defaults."""
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": "\n\n".join(contents)},
            ],
            "reasoning_effort": _EFFORT[thinking],
            "include_reasoning": False,
        }
        if tools:
            body["tools"] = [{"type": "function", "function": tool.model_dump()} for tool in tools]
        elif schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": _strict(schema)},
            }
        t0 = time.perf_counter()
        try:
            response = self._http.post(URL, json=body)
        except httpx.TimeoutException:
            raise LLMTimeout(f"timeout calling {model}") from None
        except httpx.HTTPError as exc:
            raise LLMServerError(f"network error calling {model}: {type(exc).__name__}") from None
        _check_status(response, model)
        try:
            answer = response.json()
            message = answer["choices"][0]["message"]
            requested = [call["function"] for call in message.get("tool_calls") or []]
            usage = answer.get("usage") or {}
            thinking_tokens = (usage.get("completion_tokens_details") or {}).get(
                "reasoning_tokens"
            ) or 0
            return RawResponse(
                text=message.get("content") or None,
                function_calls=[(call["name"], _arguments(call, model)) for call in requested],
                tokens_in=usage.get("prompt_tokens") or 0,
                # Groq counts reasoning inside completion_tokens; the app counts it apart.
                tokens_out=max(0, (usage.get("completion_tokens") or 0) - thinking_tokens),
                tokens_thinking=thinking_tokens,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise LLMServerError(f"unreadable answer from {model}") from None


def _check_status(response: httpx.Response, model: str) -> None:
    """Raise the rca.errors type for an HTTP error status."""
    status = response.status_code
    if status == 200:
        return
    if status == 429:
        raise LLMRateLimited(f"429 from {model}", _retry_after(response))
    if status == 404:
        raise LLMModelNotFound(f"404 from {model}")
    if 400 <= status < 500:
        raise LLMRequestRejected(f"{status} from {model}")
    raise LLMServerError(f"{status} from {model}")


def _retry_after(response: httpx.Response) -> float | None:
    """The Retry-After header in seconds, if there is one."""
    try:
        return float(response.headers["retry-after"])
    except (KeyError, ValueError):
        return None


def _arguments(call: dict[str, Any], model: str) -> dict[str, Any]:
    """A tool call's arguments, which Groq sends as JSON text."""
    try:
        arguments = json.loads(call.get("arguments") or "{}")
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        raise LLMBadOutput(f"unreadable tool arguments from {model}")
    return arguments


def _strict(schema: Any) -> Any:
    """A copy of `schema` as strict mode wants it: every field required, no others allowed.

    A default is dropped because the model must now write the field; Pydantic still checks the
    answer against the original schema.
    """
    if isinstance(schema, list):
        return [_strict(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    strict = {
        key: {name: _strict(field) for name, field in value.items()}
        if key in ("properties", "$defs")
        else _strict(value)
        for key, value in schema.items()
        if key != "default"
    }
    if "properties" in strict:
        strict["required"] = list(strict["properties"])
        strict["additionalProperties"] = False
    return strict
