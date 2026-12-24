"""Moving from one AI model to the next: Gemini's default, its fallback, then the backup provider.

The models here have a script and a cost in seconds on a fake clock, so each test covers the time
limit of a run (180 s) as well as who was asked.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import SecretStr
from tests.agent_fakes import FakeTools, make_settings
from tests.fakes import MemoryStore, ok
from tests.unit.test_error_matrix import RecordingRepo, make_report, make_state
from tests.unit.test_gateway import GOOD, Answer, settings

from rca.agents.context import AgentContext
from rca.config import ConfigError, Settings
from rca.errors import (
    BudgetExceeded,
    LLMBadOutput,
    LLMModelNotFound,
    LLMRateLimited,
    LLMRequestRejected,
    LLMServerError,
    LLMTimeout,
    LLMUnavailable,
    PromptTooLarge,
    QuotaExhausted,
    RCAError,
)
from rca.llm.gateway import GeminiGateway
from rca.llm.gemini_client import RawResponse
from rca.log_format import JsonFormatter
from rca.orchestration import nodes
from rca.orchestration.routing import review_reasons
from rca.schemas.llm import LLMResult
from rca.ui.report_view import SWITCH_REASONS, switch_notes
from rca.ui.text import plain_reason

FIRST, SECOND, BACKUP = "m-default", "m-fallback", "m-backup"
CUT_OFF = RawResponse(text='{"category": "DB', tokens_in=100, tokens_out=20)
Reply = tuple[RawResponse | Exception, float]
ANSWERS: Reply = (ok(GOOD), 2)


@dataclass
class World:
    """A fake clock, a provider client on it, and every request sent."""

    replies: dict[str, Callable[[int], Reply]]
    now: float = 0.0
    sent: list[str] = field(default_factory=list)

    def generate(self, *, model: str, **_: Any) -> RawResponse:
        """Answer for `model` with its scripted reply to its nth request, taking its time."""
        self.sent.append(model)
        reply, seconds = self.replies[model](self.sent.count(model))
        self.now += seconds
        if isinstance(reply, Exception):
            raise reply
        return reply

    def sleep(self, seconds: float) -> None:
        """Let the time pass."""
        self.now += seconds


class Client:
    """One provider of a World; a separate object per provider, as in the app."""

    def __init__(self, world: World) -> None:
        """Send through `world`."""
        self.generate = world.generate


def always(reply: RawResponse | Exception, seconds: float) -> Callable[[int], Reply]:
    """The same reply every time."""
    return lambda _: (reply, seconds)


def build(
    first: Callable[[int], Reply],
    second: Callable[[int], Reply] = lambda _: ANSWERS,
    backup: Callable[[int], Reply] | None = None,
    store: MemoryStore | None = None,
    **over: Any,
) -> tuple[World, GeminiGateway]:
    """A gateway over scripted models; with `backup`, a second provider is switched on."""
    world = World({FIRST: first, SECOND: second, BACKUP: backup or always(ok(GOOD), 2)})
    if backup:
        over["llm_model_backup"] = BACKUP
    gateway = GeminiGateway(
        Client(world),
        settings(llm_backup_rpm=60000, **over),
        store or MemoryStore(),
        b"s",
        sleep=world.sleep,
        clock=lambda: world.now,
        pause_clock=lambda: world.now,
        backup_client=Client(world) if backup else None,
    )
    return world, gateway


def ask(gateway: GeminiGateway, **over: Any) -> LLMResult[Answer]:
    """One solution call in a run that ends at 180 s."""
    args = {"task": "solution", "system": "s", "user_parts": ["e"], "schema": Answer}
    return gateway.generate_structured(**{**args, "deadline": 180.0, "max_calls": 2, **over})


def by_attempt(*replies: Reply) -> Callable[[int], Reply]:
    """The nth reply to the nth request; the last one repeats."""
    return lambda attempt: replies[min(attempt, len(replies)) - 1]


@pytest.mark.parametrize(
    ("first", "start", "asked", "reason"),
    [
        (always(LLMTimeout("t"), 30), 0, 2, "timeout"),
        (always(LLMTimeout("t"), 30), 60, 2, "timeout"),
        (always(LLMTimeout("t"), 30), 100, 1, "timeout"),
        (always(LLMRateLimited("429"), 0.2), 0, 2, "rate_limit"),
        (always(LLMRateLimited("429", 40), 0.2), 0, 1, "rate_limit"),
        (always(LLMServerError("503"), 0.5), 0, 3, "server_error"),
        (always(LLMModelNotFound("404"), 0.2), 0, 1, "model_gone"),
        (always(CUT_OFF, 3), 0, 2, "bad_answer"),
        (by_attempt((CUT_OFF, 3), (LLMServerError("503"), 1)), 0, 4, "server_error"),
    ],
)
def test_a_healthy_second_model_answers(first, start, asked, reason) -> None:
    world, gateway = build(first)
    world.now = start
    result = ask(gateway)
    assert world.sent == [FIRST] * asked + [SECOND] and world.now <= 180
    assert result.data == GOOD and result.used_fallback_model and not result.used_backup_provider
    assert [(s.from_model, s.to_model, s.reason) for s in result.switches] == [
        (FIRST, SECOND, reason)
    ]


@pytest.mark.parametrize(
    "failure",
    [LLMTimeout("t"), LLMRateLimited("429"), LLMServerError("503"), LLMRequestRejected("403")],
)
def test_the_backup_provider_answers_when_gemini_cannot(failure) -> None:
    seconds = 30 if isinstance(failure, LLMTimeout) else 0.2
    broken = always(failure, seconds)
    world, gateway = build(broken, broken, always(ok(GOOD), 2))
    result = ask(gateway)
    assert result.model == BACKUP and result.used_backup_provider and world.now <= 180
    assert world.sent[-1] == BACKUP and result.switches[-1].to_model == BACKUP


def test_a_refused_key_is_tried_once_per_provider() -> None:
    refused = always(LLMRequestRejected("403"), 0.2)
    world, gateway = build(refused, refused, always(ok(GOOD), 2))
    assert ask(gateway).model == BACKUP
    assert world.sent == [FIRST, BACKUP]


def test_every_model_failing_ends_in_time_and_names_each_reason() -> None:
    slow = always(LLMTimeout("t"), 30)
    world, gateway = build(slow, slow, slow)
    with pytest.raises(LLMUnavailable) as failed:
        ask(gateway)
    assert world.now <= 180 and {FIRST, SECOND, BACKUP} == set(world.sent)
    assert [s.to_model for s in failed.value.switches] == [SECOND, BACKUP, ""]
    assert failed.value.spent.calls == 1  # one question, however many models heard it


def test_a_used_up_daily_quota_sends_nothing_and_the_backup_takes_over() -> None:
    class GeminiUsedUp(MemoryStore):
        """Gemini's two models are at their stop of 90; the backup is not."""

        def requests_today(self, model: str) -> int:
            return 90 if model != BACKUP else 0

    world, gateway = build(lambda _: ANSWERS, backup=always(ok(GOOD), 2), store=GeminiUsedUp())
    result = ask(gateway)
    assert world.sent == [BACKUP]
    assert [s.reason for s in result.switches] == ["daily_quota", "daily_quota"]


def test_the_backup_has_its_own_daily_stop() -> None:
    world, gateway = build(
        lambda _: ANSWERS, backup=always(ok(GOOD), 2), store=MemoryStore(90), llm_backup_rpd=50
    )
    with pytest.raises(QuotaExhausted):
        ask(gateway)
    assert world.sent == []


def test_a_prompt_too_long_for_the_backup_keeps_the_real_reason() -> None:
    broken = always(LLMServerError("503"), 0.5)
    world, gateway = build(broken, broken, always(ok(GOOD), 2), llm_backup_max_input_tokens=500)
    with pytest.raises(LLMUnavailable, match="503") as failed:
        ask(gateway, user_parts=["x" * 4000])
    assert BACKUP not in world.sent
    assert failed.value.switches[-1].reason == "prompt_too_large"
    with pytest.raises(PromptTooLarge):  # over Gemini's own cap: no model is asked at all
        ask(gateway, user_parts=["x" * 90_000])


def test_bad_answers_everywhere_are_repaired_once_only() -> None:
    world, gateway = build(always(CUT_OFF, 1), always(CUT_OFF, 1), always(CUT_OFF, 1))
    with pytest.raises(LLMBadOutput) as failed:
        ask(gateway)
    assert world.sent == [FIRST, FIRST, SECOND, BACKUP]
    assert failed.value.spent.calls == 2


def test_the_token_budget_also_stops_the_next_model() -> None:
    world, gateway = build(always(CUT_OFF, 1), llm_output_allowance_tokens=500)
    with pytest.raises(BudgetExceeded):
        ask(gateway, max_tokens=600, max_calls=1)
    assert world.sent == [FIRST]


def test_an_answer_from_another_model_is_not_cached() -> None:
    store = MemoryStore()
    broken = always(CUT_OFF, 1)
    _, gateway = build(broken, broken, always(ok(GOOD), 2), store=store)
    assert ask(gateway).model == BACKUP and store.cache == {}


def test_with_the_backup_off_only_gemini_is_known() -> None:
    world, gateway = build(always(LLMServerError("503"), 0.5), always(LLMServerError("503"), 0.5))
    with pytest.raises(LLMUnavailable):
        ask(gateway)
    assert BACKUP not in world.sent and Settings(_env_file=None).llm_model_backup == ""


# ---------------------------------------------------------------- settings
def test_the_backup_needs_a_key_and_a_model_of_its_own() -> None:
    with pytest.raises(ValueError, match="LLM_MODEL_BACKUP"):
        settings(llm_model_backup=SECOND)
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        settings(groq_api_key=SecretStr("replace-me")).require("groq_api_key")


# ---------------------------------------------------------------- what people see
def test_each_switch_is_one_log_event_with_its_reason(caplog) -> None:
    caplog.set_level(logging.WARNING)
    _, gateway = build(always(LLMTimeout("t"), 30))
    ask(gateway, run_id="r-1", agent="solution")
    record = next(r for r in caplog.records if "gave no answer" in r.getMessage())
    line = json.loads(JsonFormatter().format(record))
    assert line["event"] == "model_switch" and line["reason"] == "timeout"
    assert (line["from_model"], line["to_model"]) == (FIRST, SECOND)
    assert (line["run_id"], line["task"], line["agent"]) == ("r-1", "solution", "solution")


@dataclass
class StepDeps:
    """Dependencies for one node over a real gateway."""

    gateway: GeminiGateway
    repo: RecordingRepo = field(default_factory=RecordingRepo)

    def context(self, run_id, step_id, calls, deadline, tokens_left, paste_ids) -> AgentContext:
        """A context with two calls; the fake clock has its own deadline."""
        config = make_settings()
        return AgentContext(config, FakeTools({}, config), self.gateway, run_id, llm_allowance=2)


def call_model(ctx: AgentContext) -> dict[str, Any]:
    """An agent body that makes one model call."""
    ctx.llm("solution", task="solution", system="s", user_parts=["e"], schema=Answer)
    return {}


def test_a_step_the_backup_answered_says_so_and_sends_the_report_to_a_person() -> None:
    broken = always(LLMRequestRejected("403"), 0.2)
    _, gateway = build(broken, broken, always(ok(GOOD), 2))
    deps = StepDeps(gateway)
    update = nodes._step(make_state(), deps, "solution", call_model)
    [step] = deps.repo.finished
    assert step["output"]["model_switches"] == [
        {"from_model": FIRST, "to_model": BACKUP, "reason": "rejected"}
    ]
    assert update["used_backup_provider"] is True
    state = make_state(report=make_report(), used_backup_provider=True)
    reason = "backup AI provider worked on this report"
    assert reason in review_reasons(state, 0.6) and plain_reason(reason) != reason
    assert reason not in review_reasons(make_state(report=make_report()), 0.6)


def test_a_failed_step_still_says_why_no_model_answered() -> None:
    broken = always(LLMRequestRejected("403"), 0.2)
    _, gateway = build(broken, broken)
    deps = StepDeps(gateway)
    update = nodes._step(make_state(), deps, "cascade_analyzer", call_model, critical=False)
    assert "used_backup_provider" not in update
    assert deps.repo.finished[0]["output"]["model_switches"][0]["to_model"] == ""


def test_the_report_page_explains_each_switch() -> None:
    switches = [
        {"from_model": FIRST, "to_model": SECOND, "reason": "daily_quota"},
        {"from_model": SECOND, "to_model": "", "reason": "timeout"},
    ]
    run = {"steps": [{"agent": "solution", "output": {"model_switches": switches}}]}
    assert switch_notes(run) == [
        "Wrote the report: m-default had no requests left today; m-fallback was asked next.",
        "Wrote the report: m-fallback took too long to answer; no other AI model was left to ask.",
    ]
    assert switch_notes({"steps": [{"agent": "solution", "output": None}]}) == []


def test_every_reason_has_plain_words() -> None:
    from typing import get_args

    from rca.schemas.llm import SwitchReason

    assert set(SWITCH_REASONS) == set(get_args(SwitchReason))


def test_errors_carry_no_switches_unless_the_gateway_set_them() -> None:
    assert RCAError("x").switches is None
