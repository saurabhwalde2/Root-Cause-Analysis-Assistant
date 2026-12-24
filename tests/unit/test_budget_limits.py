"""Run limits at the agent boundary: what a step is charged, and what it may still spend."""

import pytest
from pydantic import BaseModel
from tests.agent_fakes import FakeTools, make_settings
from tests.fakes import MemoryStore, ScriptedClient

from rca.agents.context import AgentContext
from rca.errors import BudgetExceeded, LLMBadOutput
from rca.llm.gateway import GeminiGateway
from rca.llm.gemini_client import RawResponse


class Answer(BaseModel):
    """A one-field schema for the scripted model."""

    category: str


def context(
    client: ScriptedClient, allowance: int = 2, tokens: int | None = None, **over: str
) -> AgentContext:
    """An AgentContext over the real gateway and a scripted client."""
    limits = {"llm_rpm": 60000, "llm_rpd": 100, "llm_output_allowance_tokens": 500}
    settings = make_settings(**limits, **over)
    gateway = GeminiGateway(client, settings, MemoryStore(), b"s", sleep=lambda s: None)
    return AgentContext(
        settings=settings,
        tools=FakeTools({}, settings),
        gateway=gateway,
        llm_allowance=allowance,
        token_allowance=tokens,
    )


def ask(ctx: AgentContext) -> None:
    """One structured call through the context."""
    ctx.llm("solution", task="solution", system="sys", user_parts=["evidence"], schema=Answer)


def test_a_failed_repair_still_charges_both_calls_and_their_tokens() -> None:
    client = ScriptedClient(RawResponse(text="no", tokens_in=300), RawResponse(text="no"))
    ctx = context(client, llm_model_default="m", llm_model_fallback="m")
    with pytest.raises(LLMBadOutput):
        ask(ctx)
    assert ctx.calls_used == 2 and ctx.tokens_in == 300
    assert not ctx.can_call()  # the allowance is spent, so the agent takes its fallback


def test_a_call_refused_before_sending_charges_nothing() -> None:
    client = ScriptedClient()
    ctx = context(client, tokens=100)  # less than the output allowance
    with pytest.raises(BudgetExceeded):
        ask(ctx)
    assert ctx.calls_used == 0 and client.calls == []


def test_tokens_left_shrinks_with_each_call_in_the_step() -> None:
    ok = RawResponse(text='{"category": "X"}', tokens_in=700, tokens_out=100)
    ctx = context(ScriptedClient(ok, ok), tokens=2000)
    ask(ctx)
    assert ctx.tokens_left == 1200
    with pytest.raises(BudgetExceeded):  # 1200 left, the next call needs ~500 + its input
        ctx.llm(
            "solution",
            task="second",
            system="sys",
            user_parts=["x" * 3000],
            schema=Answer,
        )
