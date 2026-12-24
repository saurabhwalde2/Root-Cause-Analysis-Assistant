"""The web search step: when it runs, what stops it, and that it never touches the report."""

import time
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr
from tests.agent_fakes import FakeTools, make_ctx, make_settings
from tests.fakes import FakeLLMGateway
from tests.unit.test_error_matrix import CORRELATION, FINDINGS, KNOWLEDGE, NO_MATCH, make_state
from tests.unit.test_routing import report
from tests.unit.test_web_solution import PAGES, FakeWeb, step

from rca.orchestration import nodes
from rca.orchestration.routing import needs_web_search, route_to_review
from rca.schemas.llm import WebSolutionLLM
from rca.schemas.state import Budget, RCAState, VerificationResult
from rca.services.deps import web_search_configured
from rca.taxonomy import RootCauseCategory

OK = VerificationResult(verdict="ok", llm_checked=True)
UNDOCUMENTED = KNOWLEDGE.model_copy(update={"origin_code_known": False})
UNKNOWN = report(RootCauseCategory.UNKNOWN)


def analysed(**over: Any) -> RCAState:
    """A run that has been through the verifier."""
    values = {"report": report(), "verification": OK, "log_findings": FINDINGS}
    return make_state(**(values | {"correlation": CORRELATION, "knowledge": KNOWLEDGE} | over))


@pytest.mark.parametrize(
    ("over", "searches"),
    [
        ({}, False),
        ({"knowledge": NO_MATCH, "report": UNKNOWN}, True),
        ({"knowledge": UNDOCUMENTED, "report": UNKNOWN}, True),
        ({"report": UNKNOWN}, True),
        ({"report": UNKNOWN, "run_mode": "eval"}, False),
        ({"report": UNKNOWN, "run_mode": "test"}, False),
    ],
)
def test_it_runs_only_for_a_failure_nobody_documented(over, searches) -> None:
    state = analysed(**over)
    assert (route_to_review(state, 0.6, lambda: True) == "web") is searches
    assert route_to_review(state, 0.6, lambda: False) != "web"


def test_a_known_cause_that_needs_review_is_not_searched() -> None:
    state = analysed(report=report().model_copy(update={"confidence": 0.3}))
    assert needs_web_search(state) is None
    assert route_to_review(state, 0.6, lambda: True) == "review"


class Repo:
    """Records what the step stores."""

    def __init__(self, today: int = 0) -> None:
        """`today` searches were already sent."""
        self.today, self.saved, self.finished = today, [], []

    def start_step(self, *args: Any) -> int:
        """A step number."""
        return 1

    def finish_step(self, step_id: int, status: str, output: Any, **kwargs: Any) -> None:
        """Keep the status and output."""
        self.finished.append((status, output))

    def web_searches_today(self) -> int:
        """Searches sent today."""
        return self.today

    def save_web_suggestion(self, run_id: str, found: dict) -> None:
        """Keep the suggestion."""
        self.saved.append(found)


def run_step(state: RCAState, web: FakeWeb, today: int = 0) -> tuple[dict, Repo, dict]:
    """The step's update, the repository it wrote to, and what the context was given."""
    answer = WebSolutionLLM(useful=True, cause="No free port.", steps=[step(1)])
    given: dict[str, Any] = {}
    gateway = FakeLLMGateway({"web_solution.suggest": answer})

    def context(run_id, step_id, allowance, deadline, tokens_left, paste_ids) -> Any:
        given.update(allowance=allowance, tokens_left=tokens_left)
        ctx = make_ctx(FakeTools({}), gateway, allowance=allowance)
        ctx.web = web
        return ctx

    repo = Repo(today)
    deps = SimpleNamespace(repo=repo, settings=make_settings(), gateway=gateway, context=context)
    return nodes.web_search_node(state, deps), repo, given


def test_it_has_a_call_of_its_own_when_the_run_has_none_left() -> None:
    spent = Budget(llm_calls_used=5, tokens_used=18_000)
    update, repo, given = run_step(analysed(report=UNKNOWN, budget=spent), FakeWeb(PAGES))
    assert given == {"allowance": 1, "tokens_left": 10_000}
    assert update["web_suggestion"].outcome == repo.saved[0]["outcome"] == "suggested"
    assert "report" not in update and "verification" not in update


@pytest.mark.parametrize(("today", "seconds"), [(30, 120), (0, 20)])
def test_the_daily_limit_and_a_short_time_stop_the_search(today, seconds) -> None:
    web = FakeWeb(PAGES)
    state = analysed(report=UNKNOWN, deadline_at=time.time() + seconds)
    _, repo, _ = run_step(state, web, today)
    assert web.queries == []
    assert repo.saved[0]["outcome"] == "failed" and repo.saved[0]["problem"]
    assert repo.saved[0]["query"] == ""  # so it does not count as a search


def test_a_crash_in_the_step_does_not_fail_the_run() -> None:
    update, repo, _ = run_step(analysed(report=UNKNOWN), FakeWeb(ValueError("bug")))
    assert "web_suggestion" not in update and update["errors"][0].agent == "web_search"
    assert repo.finished[0][0] == "error"


@pytest.mark.parametrize(
    ("enabled", "key", "on"),
    [(True, "tvly-x", True), (False, "tvly-x", False), (True, "replace-me", False)],
)
def test_it_needs_the_setting_and_a_real_key(enabled, key, on) -> None:
    settings = make_settings(web_search_enabled=enabled, tavily_api_key=SecretStr(key))
    assert web_search_configured(settings) is on
    assert not web_search_configured(make_settings(web_search_enabled=True))
