"""The error-handling matrix (DESIGN §6), one test per row that is not covered elsewhere.

Rows already tested in other files: 429 storm, timeouts / 5xx, daily quota stop and invalid
output (test_gateway.py), quarantined instructions (test_agents.py, test_tools_and_rag.py),
widening an empty window (test_agents.py), the hallucinated-citation loop through the real
graph (integration/test_graph_e2e.py), the restart sweep (integration/test_error_matrix_db.py).
"""

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout
from tests.agent_fakes import FakeTools, make_ctx, make_settings
from tests.fakes import FakeLLMGateway, NullRecorder

from rca.agents import log_analysis, solution, verifier
from rca.agents.context import AgentContext
from rca.agents.tool_round import run_tool_round
from rca.api.main import create_app
from rca.errors import (
    DeadlineExceeded,
    LLMBadOutput,
    LLMRateLimited,
    LLMTimeout,
    LLMUnavailable,
    QuotaExhausted,
    ToolError,
)
from rca.orchestration import nodes
from rca.orchestration.graph import build_graph
from rca.orchestration.routing import review_reasons, route_after_search, route_after_verify
from rca.schemas.findings import CorrelationReport, TimelineEntry
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.schemas.knowledge import KbHit, KnowledgeResult
from rca.schemas.llm import RootCauseDraftLLM, ToolRequest
from rca.schemas.report import RootCauseReport
from rca.schemas.state import Budget, RCAState, StepError
from rca.taxonomy import RootCauseCategory, ServiceId, Severity
from rca.tools.log_tools import ClusterRow, ErrorSummary
from rca.tools.registry import ToolRunner

REPORTED_AT = datetime(2026, 11, 2, 10, 41, tzinfo=UTC)
WINDOW = TimeWindow(
    start=REPORTED_AT - timedelta(minutes=30), end=REPORTED_AT + timedelta(minutes=10)
)
INCIDENT = IncidentInput(
    incident_id="INC-2041",
    title="Checkout failing with 502",
    symptom="since ~10:42 UTC",
    severity=Severity.SEV2,
    reported_at=REPORTED_AT,
    affected_services=[ServiceId.PAYMENT_SERVICE],
    window=WINDOW,
)
PAYMENT = ServiceId.PAYMENT_SERVICE
EMPTY_SUMMARY = ErrorSummary(total_events=0, error_events=0, clusters=[], latency=[])
SUMMARY = ErrorSummary(
    total_events=900,
    error_events=30,
    clusters=[
        ClusterRow(
            service="payment-service",
            level="ERROR",
            error_code="PAY-4012",
            count=30,
            first_seen=REPORTED_AT,
            last_seen=REPORTED_AT,
            sample_log_ids=[88123],
            sample_message="Could not get a database connection",
        )
    ],
    latency=[],
)
FINDINGS = log_analysis.run(INCIDENT, make_ctx(FakeTools({"get_error_summary": SUMMARY})))
CORRELATION = CorrelationReport(
    origin_service=PAYMENT,
    origin_share=0.93,
    pattern="cascading",
    first_error_at=REPORTED_AT,
    timeline=[
        TimelineEntry(ts=REPORTED_AT, service=PAYMENT, signal="PAY-4012", ref_id="log:88123")
    ],
    traces_examined=40,
)
POOL_DOC_HIT = KbHit(
    chunk_id="KI-007#c1",
    doc_id="KI-007",
    doc_type="known_issue",
    title="DB pool exhaustion",
    category="DB_POOL_EXHAUSTION",
    content="...",
    cosine=0.88,
    rrf=0.05,
    code_match=True,
    doc_codes=["PAY-4012"],
)
KNOWLEDGE = KnowledgeResult(
    query_text="PAY-4012 payment-service",
    query_codes=["PAY-4012"],
    relevant=True,
    top_cosine=0.88,
    hits=[POOL_DOC_HIT],
    origin_code="PAY-4012",
    origin_code_known=True,
)
NO_MATCH = KnowledgeResult(
    query_text="PAY-4012 payment-service",
    query_codes=["PAY-4012"],
    relevant=False,
    top_cosine=0.61,
    hits=[],
    origin_code="PAY-4012",
    origin_code_known=False,
)
DRAFT = RootCauseDraftLLM(
    root_cause_category="DB_POOL_EXHAUSTION",
    origin_service="payment-service",
    summary="The payment-service connection pool is exhausted.",
    reasoning_steps=["payment-service fails first [log:88123]"],
    confidence=0.95,
    evidence_refs=["log:88123"],
    alternative_hypotheses=[],
    recommended_fix=[],
    verification_steps=[],
    escalate_to="",
)


def make_state(**updates: Any) -> RCAState:
    """A run state for INCIDENT with the given fields set."""
    state = RCAState(run_id="run-1", deadline_at=time.time() + 120, incident=INCIDENT)
    return state.model_copy(update=updates)


def make_report(**updates: Any) -> RootCauseReport:
    """A grounded DB-pool report with the given fields changed."""
    report = RootCauseReport(
        root_cause_category=RootCauseCategory.DB_POOL_EXHAUSTION,
        origin_service=PAYMENT,
        summary="Pool exhausted on payment-service.",
        reasoning_steps=["payment-service fails first [log:88123]"],
        confidence=0.9,
        evidence_refs=["kb:KI-007#c1", "log:88123"],
    )
    return report.model_copy(update=updates)


# ------------------------------------------------------------------ node wrapper
@dataclass
class RecordingRepo:
    """Stands in for the Repository's step methods; keeps what was written."""

    finished: list[dict[str, Any]] = field(default_factory=list)

    def start_step(self, run_id: str, agent_name: str, reason: str | None = None) -> int:
        """Hand out the next step ID."""
        return len(self.finished) + 1

    def finish_step(self, step_id: int, status: str, output: Any, **counters: Any) -> None:
        """Keep what the step wrote."""
        self.finished.append({"status": status, "output": output, **counters})


@dataclass
class StepDeps:
    """The slice of Deps that the node wrapper uses."""

    gateway: Any = None
    settings: Any = field(default_factory=make_settings)
    repo: RecordingRepo = field(default_factory=RecordingRepo)

    def context(
        self,
        run_id: str | None,
        step_id: int | None,
        allowance: int,
        deadline: float | None,
        tokens_left: int | None = None,
        paste_ids: Sequence[int] = (),
    ) -> AgentContext:
        """An AgentContext over fake tools, like Deps.context."""
        return AgentContext(
            settings=self.settings,
            tools=FakeTools({}, self.settings),
            gateway=self.gateway if allowance else None,
            run_id=run_id,
            step_id=step_id,
            deadline=deadline,
            llm_allowance=allowance,
            token_allowance=tokens_left,
        )


def failing_agent(ctx: AgentContext) -> dict[str, Any]:
    """An agent body that always raises."""
    raise RuntimeError("boom")


HIDDEN = "RuntimeError (details in the API log)"


def test_a_failing_specialist_is_recorded_and_the_run_carries_on() -> None:
    deps = StepDeps()
    update = nodes._step(make_state(), deps, "cascade_analyzer", failing_agent, critical=False)
    assert update == {"errors": [StepError(agent="cascade_analyzer", error=HIDDEN)]}
    assert deps.repo.finished[0]["status"] == "error"
    assert deps.repo.finished[0]["error"] == HIDDEN


def test_a_failing_core_node_fails_the_run_with_a_readable_reason() -> None:
    deps = StepDeps()
    with pytest.raises(nodes.NodeFailed, match=r"log_analysis failed: RuntimeError \(details"):
        nodes._step(make_state(), deps, "log_analysis", failing_agent)
    assert deps.repo.finished[0]["status"] == "error"


def test_an_unexpected_step_error_is_logged_with_its_traceback(caplog) -> None:
    def leaks(ctx: AgentContext) -> dict[str, Any]:
        raise RuntimeError('Failing row contains (INC-9999, "reviewer.one@example.com")')

    with caplog.at_level("ERROR", logger="rca.orchestration.nodes"):
        with pytest.raises(nodes.NodeFailed) as failed:
            nodes._step(make_state(), StepDeps(), "error_correlation", leaks)
    assert "reviewer.one" not in str(failed.value)  # the user sees only the type
    record = caplog.records[-1]
    assert record.exc_info and record.exc_info[0] is RuntimeError  # engineers get the trace
    assert record.run_id == make_state().run_id


def test_a_domain_error_keeps_its_readable_message() -> None:
    def tool_failed(ctx: AgentContext) -> dict[str, Any]:
        raise ToolError("get_error_summary: database error: QueryCanceled")

    with pytest.raises(nodes.NodeFailed, match="ToolError: get_error_summary: database error"):
        nodes._step(make_state(), StepDeps(), "log_analysis", tool_failed)


def test_past_the_run_deadline_nodes_get_no_llm_calls() -> None:
    seen: list[int] = []

    def agent(ctx: AgentContext) -> dict[str, Any]:
        seen.append(ctx.llm_allowance)
        return {}

    deps = StepDeps(gateway=FakeLLMGateway())
    nodes._step(make_state(), deps, "solution", agent)
    nodes._step(make_state(deadline_at=time.time() - 1), deps, "solution", agent)
    assert seen[0] > 0 and seen[1] == 0


# ------------------------------------------------------------------ no logs after widening
def test_no_logs_even_after_widening_gives_unknown_insufficient_data() -> None:
    tools = FakeTools({"get_error_summary": EMPTY_SUMMARY, "get_kb_doc": None})
    findings = log_analysis.run(INCIDENT, make_ctx(tools))
    assert findings.total_events == 0 and findings.window_start < WINDOW.start

    gateway = FakeLLMGateway({"solution.report": DRAFT})
    empty_correlation = CorrelationReport(
        origin_service=None, origin_share=0, pattern="unclear", first_error_at=None
    )
    ctx = make_ctx(tools, gateway, allowance=2)
    # a KB match on the ticket title alone must not produce a category
    report = solution.run(INCIDENT, findings, empty_correlation, KNOWLEDGE, ctx)
    assert report.root_cause_category == RootCauseCategory.UNKNOWN
    assert report.summary.startswith("Insufficient data") and report.origin_service is None
    assert report.deterministic and gateway.calls == []
    assert review_reasons(make_state(report=report), threshold=0.6)


# ------------------------------------------------------------------ no KB match after expansion
def test_no_relevant_match_is_expanded_once_then_solved() -> None:
    first = make_state(knowledge=NO_MATCH, budget=Budget(search_attempts=1))
    second = make_state(knowledge=NO_MATCH, budget=Budget(search_attempts=2))
    assert route_after_search(first) == "expand"
    assert route_after_search(second) == "solve"


def test_the_expanded_search_result_goes_straight_to_the_solution() -> None:
    # Back through knowledge_search, the original query would overwrite the expanded hits.
    graph = build_graph(StepDeps(), None).get_graph()
    assert {edge.target for edge in graph.edges if edge.source == "expand_search"} == {"solution"}


def test_no_relevant_match_caps_confidence_and_sends_the_report_to_review() -> None:
    gateway = FakeLLMGateway({"solution.report": DRAFT})
    ctx = make_ctx(FakeTools({}), gateway, allowance=2)
    report = solution.run(INCIDENT, FINDINGS, CORRELATION, NO_MATCH, ctx)
    assert report.confidence <= 0.5 and report.origin_service == PAYMENT
    reasons = review_reasons(make_state(report=report), threshold=0.6)
    assert any(reason.startswith("confidence") for reason in reasons)


# ------------------------------------------------------------------ bad tool arguments
def test_bad_tool_arguments_go_back_as_errors_and_count_toward_the_limit() -> None:
    def no_database() -> Any:
        raise AssertionError("an invalid request must not reach the database")

    settings = make_settings()
    recorder = NullRecorder()
    tools = ToolRunner(no_database, None, settings, recorder)
    bad_request = ToolRequest(name="query_logs", args={"service": "payment-service", "limit": 5000})
    gateway = FakeLLMGateway({"log_analysis.tool_round": [bad_request] * 4})
    ctx = AgentContext(settings=settings, tools=tools, gateway=gateway, llm_allowance=2)

    outcomes = run_tool_round(
        ctx, "log_analysis", system="s", user_parts=["u"], prompt_version="v1"
    )
    assert len(outcomes) == settings.tool_max_calls_per_turn  # the fourth request is dropped
    assert all(outcome.allowed and not outcome.ok and outcome.error for outcome in outcomes)
    assert len(recorder.tool_calls) == 3 and ctx.calls_used == 1


# ------------------------------------------------------------------ citations not retrieved
def test_a_citation_that_was_not_retrieved_is_revised_once_then_capped() -> None:
    report = make_report(evidence_refs=["kb:KI-999#c4", "log:88123"])
    ctx = make_ctx(FakeTools({}))
    first = verifier.run(report, FINDINGS, CORRELATION, KNOWLEDGE, ctx, regenerations_left=1)
    assert first.verdict == "revise" and first.invalid_refs == ["kb:KI-999#c4"]
    state = make_state(report=report, verification=first, budget=Budget())
    assert route_after_verify(state) == "regenerate"

    second = verifier.run(report, FINDINGS, CORRELATION, KNOWLEDGE, ctx, regenerations_left=0)
    assert second.verdict == "needs_human"
    shown = verifier.apply_verification(report, second)
    assert shown.evidence_refs == ["log:88123"] and shown.confidence <= 0.4
    spent = make_state(report=report, verification=second, budget=Budget(regenerations=1))
    assert route_after_verify(spent) == "review"


def test_a_revision_the_run_cannot_afford_goes_to_review_instead() -> None:
    report = make_report(evidence_refs=["kb:KI-999#c4", "log:88123"])
    base = make_state(
        report=report, log_findings=FINDINGS, correlation=CORRELATION, knowledge=KNOWLEDGE
    )
    with_calls = nodes.verifier_node(base, StepDeps())["verification"]
    assert with_calls.verdict == "revise"

    out_of_calls = base.model_copy(update={"budget": Budget(llm_calls_used=5)})
    verification = nodes.verifier_node(out_of_calls, StepDeps())["verification"]
    assert verification.verdict == "needs_human"
    state = out_of_calls.model_copy(update={"verification": verification})
    assert route_after_verify(state) == "review"
    assert verifier.apply_verification(report, verification).confidence <= 0.4


def test_a_category_no_retrieved_document_carries_becomes_unknown() -> None:
    report = make_report(root_cause_category=RootCauseCategory.CACHE_TIMEOUT)
    result = verifier.run(report, FINDINGS, CORRELATION, KNOWLEDGE, make_ctx(FakeTools({})))
    shown = verifier.apply_verification(report, result)
    assert result.verdict == "needs_human" and not result.category_grounded
    assert shown.root_cause_category == RootCauseCategory.UNKNOWN and shown.confidence <= 0.5
    assert shown.alternative_hypotheses[0].category == RootCauseCategory.CACHE_TIMEOUT


# ------------------------------------------------------------------ every LLM failure
LLM_FAILURES = [
    LLMBadOutput("still invalid after repair"),
    QuotaExhausted("90 % of RPD used"),
    LLMUnavailable("all models failed"),
    LLMRateLimited("429", retry_after_s=8),
    LLMTimeout("30 s"),
    DeadlineExceeded("8 s left"),
]


@pytest.mark.parametrize("failure", LLM_FAILURES, ids=lambda error: type(error).__name__)
def test_every_llm_failure_ends_in_the_deterministic_path(failure: Exception) -> None:
    tools = FakeTools({"get_error_summary": SUMMARY, "get_kb_doc": None})
    gateway = FakeLLMGateway({"solution.report": failure, "log_analysis.summary": failure})
    findings = log_analysis.run(INCIDENT, make_ctx(tools, gateway, allowance=1))
    assert findings.clusters  # the SQL findings stand on their own

    report = solution.run(
        INCIDENT, findings, CORRELATION, KNOWLEDGE, make_ctx(tools, gateway, allowance=1)
    )
    assert report.deterministic and type(failure).__name__ in report.reasoning_steps[-1]
    assert report.root_cause_category == RootCauseCategory.DB_POOL_EXHAUSTION


# ------------------------------------------------------------------ database down
class _DatabaseDown:
    """A service whose every database read fails, as when Postgres is stopped."""

    def __init__(self, error: Exception) -> None:
        """Fail every database call with `error`."""
        self.error = error
        self.deps = SimpleNamespace(repo=self, settings=make_settings(), gateway=None)

    def ping(self) -> None:
        """Fail, as a stopped database does."""
        raise self.error

    def count_incidents(self) -> int:
        """Fail, as a stopped database does."""
        raise self.error

    def session_user(self, token_hash: str) -> dict:
        """Fail, as a stopped database does."""
        raise self.error


@pytest.mark.parametrize(
    "error",
    [psycopg.OperationalError("connection refused"), PoolTimeout("no connection in 5 s")],
    ids=["refused", "pool-timeout"],
)
def test_database_down_gives_503_not_a_stack_trace(error: Exception) -> None:
    app = create_app(lambda: (_DatabaseDown(error), lambda: None))
    with TestClient(app, base_url="http://localhost", raise_server_exceptions=False) as client:
        health = client.get("/health")
        incidents = client.get("/incidents", headers={"Authorization": "Bearer t"})
    assert health.status_code == 503 and health.json()["db"] is False
    assert incidents.status_code == 503
    assert incidents.json() == {"error": "database unavailable, try again shortly"}
