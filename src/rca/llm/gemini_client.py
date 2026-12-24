"""google-genai adapter. The only module that imports google.genai (RULES 2).

Stateless generateContent calls. SDK errors are translated into rca.errors types so nothing
above this module depends on the SDK.
"""

import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import httpx2
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from rca.errors import (
    LLMModelNotFound,
    LLMRateLimited,
    LLMRequestRejected,
    LLMServerError,
    LLMTimeout,
)
from rca.schemas.llm import ToolDecl

_THINKING = {
    "minimal": types.ThinkingLevel.MINIMAL,
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
}
# The SDK sends with httpx2, or with httpx in some setups, and their errors share no base class.
_TIMEOUTS = (httpx.TimeoutException, httpx2.TimeoutException, TimeoutError)
_NETWORK_ERRORS = (httpx.TransportError, httpx2.TransportError)


@dataclass
class RawResponse:
    """What came back: text or function calls, token counts, latency."""

    text: str | None
    function_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0
    latency_ms: int = 0


class GeminiClient:
    """The google-genai client behind the LLMClient port."""

    def __init__(self, api_key: str, timeout_s: int) -> None:
        """Create the SDK client with a per-request timeout."""
        self._client = genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=timeout_s * 1000)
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
        """One generateContent call. Temperature/top_p are left at the model defaults."""
        config = types.GenerateContentConfig(
            system_instruction=system,
            thinking_config=types.ThinkingConfig(thinking_level=_THINKING[thinking]),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        if tools:
            config.tools = [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=tool.name,
                            description=tool.description,
                            parameters_json_schema=tool.parameters,
                        )
                        for tool in tools
                    ]
                )
            ]
        elif schema is not None:
            config.response_mime_type = "application/json"
            config.response_json_schema = schema
        t0 = time.perf_counter()
        try:
            resp = self._client.models.generate_content(
                model=model, contents=contents, config=config
            )
        except genai_errors.ClientError as exc:
            if exc.code == 429:
                raise LLMRateLimited(f"429 from {model}", _retry_after(exc)) from None
            if exc.code == 404:
                raise LLMModelNotFound(f"404 from {model}: {exc.status}") from None
            raise LLMRequestRejected(f"{exc.code} from {model}: {exc.status}") from None
        except genai_errors.ServerError as exc:
            raise LLMServerError(f"{exc.code} from {model}") from None
        except _TIMEOUTS:
            raise LLMTimeout(f"timeout calling {model}") from None
        except _NETWORK_ERRORS as exc:
            # No network, DNS failure or reset connection. The SDK re-raises these as they are,
            # and the agents fall back only on rca.errors types. This clause stays after the
            # timeout one, because a timeout is also a TransportError.
            raise LLMServerError(f"network error calling {model}: {type(exc).__name__}") from None
        except genai_errors.APIError as exc:  # a status the SDK maps to neither 4xx nor 5xx
            raise LLMServerError(f"{exc.code} from {model}") from None
        usage = resp.usage_metadata
        calls = [(fc.name or "", dict(fc.args or {})) for fc in (resp.function_calls or [])]
        return RawResponse(
            text=_text(resp),
            function_calls=calls,
            tokens_in=(usage.prompt_token_count or 0) if usage else 0,
            tokens_out=(usage.candidates_token_count or 0) if usage else 0,
            tokens_thinking=(usage.thoughts_token_count or 0) if usage else 0,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )


def _text(resp: types.GenerateContentResponse) -> str | None:
    """Concatenate text parts, ignoring thought parts (avoids the SDK's mixed-part warning)."""
    if not resp.candidates or not resp.candidates[0].content:
        return None
    parts = resp.candidates[0].content.parts or []
    text = "".join(part.text for part in parts if part.text and not part.thought)
    return text or None


def _retry_after(exc: genai_errors.APIError) -> float | None:
    """The Retry-After header of a 429, in seconds, if there is one."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) or {}
    value = headers.get("retry-after") if hasattr(headers, "get") else None
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
