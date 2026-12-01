"""Test doubles: a scripted model client, an in-memory call store, and a fake gateway for agents."""

import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from rca.db.repositories import LLMCallRecord
from rca.errors import LLMUnavailable
from rca.llm.gemini_client import RawResponse
from rca.schemas.llm import LLMResult, ToolDecl, ToolRequest, Usage


class ScriptedClient:
    """Returns (or raises) the scripted items in order; records every call it receives."""

    def __init__(self, *script: RawResponse | Exception) -> None:
        """Answer requests with the scripted responses or errors, in order."""
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def generate(self, **kwargs: Any) -> RawResponse:
        """Record the request and return (or raise) the next scripted item."""
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def ok(payload: dict | BaseModel, tokens: int = 100) -> RawResponse:
    """A successful model response carrying `payload` as its JSON text."""
    text = payload.model_dump_json() if isinstance(payload, BaseModel) else json.dumps(payload)
    return RawResponse(text=text, tokens_in=tokens, tokens_out=20)


class MemoryStore:
    """In-memory stand-in for the Repository's LLM-call, quota and cache methods."""

    def __init__(self, used_today: int = 0) -> None:
        """Start with `used_today` requests already counted."""
        self.records: list[LLMCallRecord] = []
        self.cache: dict[str, dict] = {}
        self.used_today = used_today

    def record_llm_call(self, record: LLMCallRecord) -> None:
        """Keep the record."""
        self.records.append(record)

    def requests_today(self, model: str) -> int:
        """Requests sent to `model` so far, plus the starting count."""
        sent = sum(1 for record in self.records if not record.cached and record.model == model)
        return self.used_today + sent

    def cache_get(self, key: str) -> dict | None:
        """The cached response, or None."""
        return self.cache.get(key)

    def cache_put(
        self, key: str, model: str, response: dict, tokens_in: int, tokens_out: int
    ) -> None:
        """Store the response."""
        self.cache[key] = response


class NullRecorder:
    """Collects tool-call records in memory instead of writing app.tool_calls rows."""

    def __init__(self) -> None:
        """Start with no calls recorded."""
        self.tool_calls: list[tuple] = []

    def record_tool_call(self, step_id, tool_name, args, rows, allowed, duration_ms, error):
        """Keep (tool, args, allowed, error) for assertions."""
        self.tool_calls.append((tool_name, args, allowed, error))


Responder = BaseModel | list[ToolRequest] | Exception | Callable[[dict], Any]


class FakeLLMGateway:
    """Agent-level fake: answers by task name with canned objects, tool requests or errors."""

    def __init__(self, responses: dict[str, Responder] | None = None) -> None:
        """Answer by task name from `responses`; record every call."""
        self.responses = responses or {}
        self.calls: list[dict[str, Any]] = []

    def generate_structured(
        self, *, task: str, schema: type, tools: list[ToolDecl] | None = None, **kwargs: Any
    ) -> LLMResult:
        """The scripted answer for the task, as an LLMResult."""
        self.calls.append({"task": task, "schema": schema, "tools": tools, **kwargs})
        resp = self.responses.get(task)
        if resp is None:
            raise LLMUnavailable(f"no scripted response for {task}")
        if callable(resp) and not isinstance(resp, BaseModel):
            resp = resp({"task": task, **kwargs})
        if isinstance(resp, Exception):
            raise resp
        if isinstance(resp, list):
            return LLMResult(tool_requests=resp, model="fake", calls=1, usage=Usage())
        return LLMResult(data=resp, model="fake", calls=1, usage=Usage(tokens_in=500))
