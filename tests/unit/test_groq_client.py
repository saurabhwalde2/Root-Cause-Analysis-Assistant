"""The Groq adapter against a fake transport: what it sends, reads and raises. No network."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from rca.agents.solution import RootCauseDraftLLM
from rca.errors import (
    LLMBadOutput,
    LLMModelNotFound,
    LLMRateLimited,
    LLMRequestRejected,
    LLMServerError,
    LLMTimeout,
)
from rca.llm.gemini_client import RawResponse
from rca.llm.groq_client import GroqClient
from rca.schemas.llm import ToolDecl

KEY = "test-key"


def client(handler: Callable[[httpx.Request], httpx.Response]) -> GroqClient:
    """A client whose requests go to `handler`."""
    return GroqClient(KEY, 30, transport=httpx.MockTransport(handler))


def answer(message: dict[str, Any], **usage: Any) -> httpx.Response:
    """A successful chat completion."""
    return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})


def send(groq: GroqClient, **over: Any) -> RawResponse:
    """One request with defaults."""
    args = {"model": "m", "system": "sys", "contents": ["a", "b"], "schema": None}
    return groq.generate(**{**args, "thinking": "low", **over})


def objects(schema: Any) -> list[dict]:
    """Every object schema inside `schema`."""
    if isinstance(schema, list):
        return [found for item in schema for found in objects(item)]
    if not isinstance(schema, dict):
        return []
    inside = [found for value in schema.values() for found in objects(value)]
    return inside + ([schema] if schema.get("type") == "object" else [])


def test_a_structured_answer_is_asked_for_and_read() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        details = {"reasoning_tokens": 30}
        return answer(
            {"content": '{"x": 1}'},
            prompt_tokens=100,
            completion_tokens=50,
            completion_tokens_details=details,
        )

    original = RootCauseDraftLLM.model_json_schema()
    raw = send(client(handler), schema=original, thinking="minimal")
    assert raw.text == '{"x": 1}'
    assert (raw.tokens_in, raw.tokens_out, raw.tokens_thinking) == (100, 20, 30)
    body = json.loads(seen[0].content)
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert [m["content"] for m in body["messages"]] == ["sys", "a\n\nb"]
    assert body["reasoning_effort"] == "low"
    assert not {"temperature", "top_p", "top_k"} & set(body)  # RULES 16
    sent = body["response_format"]["json_schema"]
    assert sent["strict"] is True and len(objects(sent["schema"])) >= 3
    for part in objects(sent["schema"]):
        assert part["additionalProperties"] is False
        assert part["required"] == list(part["properties"])
    assert original == RootCauseDraftLLM.model_json_schema()  # the caller's copy is untouched


def test_tools_are_declared_and_their_arguments_parsed() -> None:
    call = {"function": {"name": "query_logs", "arguments": '{"service": "s"}'}}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["tools"][0]["function"]["name"] == "query_logs"
        assert "response_format" not in body
        return answer({"content": None, "tool_calls": [call]})

    tool = ToolDecl(name="query_logs", description="d", parameters={"type": "object"})
    assert send(client(handler), tools=[tool]).function_calls == [("query_logs", {"service": "s"})]


@pytest.mark.parametrize("arguments", ["{not json", "[1]"])
def test_unreadable_tool_arguments_are_a_bad_answer(arguments: str) -> None:
    call = {"function": {"name": "query_logs", "arguments": arguments}}
    with pytest.raises(LLMBadOutput):
        send(client(lambda _: answer({"tool_calls": [call]})))


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, LLMRequestRejected),
        (401, LLMRequestRejected),
        (403, LLMRequestRejected),
        (404, LLMModelNotFound),
        (413, LLMRequestRejected),
        (429, LLMRateLimited),
        (500, LLMServerError),
        (503, LLMServerError),
        (302, LLMServerError),
    ],
)
def test_error_statuses_become_the_apps_errors_without_the_reply_text(status, error) -> None:
    reply = httpx.Response(status, json={"error": {"message": "part of the prompt"}})
    with pytest.raises(error) as failed:
        send(client(lambda _: reply))
    assert "part of the prompt" not in str(failed.value) and KEY not in str(failed.value)


@pytest.mark.parametrize(("header", "seconds"), [("7", 7.0), ("soon", None), (None, None)])
def test_retry_after_is_read(header: str | None, seconds: float | None) -> None:
    headers = {"retry-after": header} if header else {}
    with pytest.raises(LLMRateLimited) as failed:
        send(client(lambda _: httpx.Response(429, headers=headers)))
    assert failed.value.retry_after_s == seconds


@pytest.mark.parametrize(
    ("raised", "error"),
    [(httpx.ReadTimeout("t"), LLMTimeout), (httpx.ConnectError("c"), LLMServerError)],
)
def test_network_failures_become_the_apps_errors(raised: Exception, error: type) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise raised

    with pytest.raises(error):
        send(client(handler))


@pytest.mark.parametrize("content", [b"<html>", b"{}", b'{"choices": []}', b"[]"])
def test_an_unreadable_reply_is_a_server_error(content: bytes) -> None:
    with pytest.raises(LLMServerError):
        send(client(lambda _: httpx.Response(200, content=content)))
