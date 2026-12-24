"""Routing: specialist triggers (TC-03 routing part), review triggers including competing evidence
(TC-06), and the budget rules that end the search and regeneration loops."""

import dataclasses
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from rca.orchestration.routing import (
    competing_evidence,
    review_reasons,
    route_after_search,
    route_after_verify,
    select_specialists,
    specialist_reasons,
)
from rca.schemas.findings import CorrelationReport, ErrorCluster, LogFindings
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.schemas.knowledge import ChangeCandidate, ChangeReport, KnowledgeResult
from rca.schemas.report import RootCauseReport
from rca.schemas.state import Budget, RCAState, VerificationResult
from rca.taxonomy import SERVICES, RootCauseCategory, ServiceId, Severity, callers_of
from rca.ui.text import plain_reason

T0 = datetime(2026, 11, 2, 10, 41, tzinfo=UTC)
SKEW_MS = 50
GATEWAY, ORDER, PAYMENT = ServiceId.API_GATEWAY, ServiceId.ORDER_SERVICE, ServiceId.PAYMENT_SERVICE
INCIDENT = IncidentInput(
    incident_id="INC-2041",
    title="Checkout failing",
    symptom="502s",
    severity=Severity.SEV2,
    reported_at=T0,
    window=TimeWindow(start=T0 - timedelta(minutes=30), end=T0 + timedelta(minutes=10)),
)


def cluster(service: ServiceId, code: str | None, after_ms: int = 0) -> ErrorCluster:
    """An error cluster first seen `after_ms` after T0."""
    seen = T0 + timedelta(milliseconds=after_ms)
    return ErrorCluster(
        service=service,
        error_code=code,
        count=10,
        first_seen=seen,
        last_seen=seen,
        sample_log_ids=[1],
        sample_message="m",
    )


def findings(*clusters: ErrorCluster, requested: list[str] | None = None) -> LogFindings:
    """Log findings with the given clusters and model suggestions."""
    return LogFindings(
        window_start=T0 - timedelta(minutes=30),
        window_end=T0 + timedelta(minutes=10),
        total_events=100,
        error_events=30,
        clusters=list(clusters),
        requested_specialists=requested or [],
    )


def correlation(pattern: str = "single", changes: list[str] | None = None) -> CorrelationReport:
    """A correlation with payment-service as origin."""
    return CorrelationReport(
        origin_service=PAYMENT,
        origin_share=0.9,
        pattern=pattern,
        first_error_at=T0,
        recent_changes=changes or [],
    )


def report(category: RootCauseCategory = RootCauseCategory.DB_POOL_EXHAUSTION) -> RootCauseReport:
    """A confident report naming `category`."""
    return RootCauseReport(
        root_cause_category=category,
        origin_service=PAYMENT,
        summary="s",
        reasoning_steps=["r"],
        confidence=0.95,
        evidence_refs=["kb:KI-007#c1"],
    )


def change(service: ServiceId, relevance: str, change_id: str) -> ChangeCandidate:
    """A change three minutes before the first error."""
    return ChangeCandidate(
        change_id=change_id,
        service=service,
        change_type="deploy",
        ts=T0 - timedelta(minutes=3),
        minutes_before_first_error=3.0,
        summary="deploy",
        relevance=relevance,
    )


def state(**updates: Any) -> RCAState:
    """A run state with the given fields set."""
    base = RCAState(run_id="r", deadline_at=time.time() + 100, incident=INCIDENT)
    return base.model_copy(update=updates)


# ------------------------------------------------------------------ specialists
CHAIN = findings(
    cluster(PAYMENT, "PAY-4012", 0), cluster(ORDER, "ORD-5003", 20), cluster(GATEWAY, "GW-5020", 40)
)


def test_cascading_pattern_starts_the_cascade_analyzer() -> None:
    reasons = specialist_reasons(state(correlation=correlation("cascading")), SKEW_MS)
    assert list(reasons) == ["cascade_analyzer"]


def test_three_services_failing_in_dependency_order_start_the_cascade_analyzer() -> None:
    reasons = specialist_reasons(state(correlation=correlation(), log_findings=CHAIN), SKEW_MS)
    assert reasons["cascade_analyzer"].startswith("3 services fail one after another")


def test_callers_that_fail_first_are_not_a_cascade() -> None:
    reversed_order = findings(
        cluster(GATEWAY, "GW-5020", 0),
        cluster(ORDER, "ORD-5003", 200),
        cluster(PAYMENT, "PAY-4012", 400),
    )
    s = state(correlation=correlation(), log_findings=reversed_order)
    assert select_specialists(s, SKEW_MS) == ["knowledge_search"]


def test_skew_within_tolerance_still_counts_as_dependency_order() -> None:
    skewed = findings(
        cluster(PAYMENT, "PAY-4012", 30),
        cluster(ORDER, "ORD-5003", 0),
        cluster(GATEWAY, "GW-5020", 10),
    )
    s = state(correlation=correlation(), log_findings=skewed)
    assert "cascade_analyzer" in specialist_reasons(s, SKEW_MS)


def test_services_that_call_each_other_do_not_crash_the_routing(monkeypatch) -> None:
    ring = dataclasses.replace(SERVICES[PAYMENT], depends_on=(GATEWAY,))
    monkeypatch.setitem(SERVICES, PAYMENT, ring)  # gateway -> order -> payment -> gateway
    at_once = findings(
        cluster(PAYMENT, "PAY-4012", 0),
        cluster(ORDER, "ORD-5003", 10),
        cluster(GATEWAY, "GW-5020", 20),
    )
    s = state(correlation=correlation(), log_findings=at_once)
    assert specialist_reasons(s, SKEW_MS)["cascade_analyzer"].startswith("3 services")


def test_benign_codes_do_not_make_a_cascade() -> None:
    benign = findings(
        cluster(PAYMENT, "PAY-4012", 0),
        cluster(ORDER, "ORD-4040", 20),
        cluster(GATEWAY, "GW-4290", 40),
    )
    assert select_specialists(state(correlation=correlation(), log_findings=benign), SKEW_MS) == [
        "knowledge_search"
    ]


def test_a_recent_change_starts_the_change_analyzer() -> None:
    s = state(correlation=correlation(changes=["CHG-311"]))
    assert specialist_reasons(s, SKEW_MS) == {
        "change_analyzer": "change CHG-311 shortly before the first error"
    }


def test_a_model_suggestion_alone_starts_nothing() -> None:
    suggested = findings(cluster(PAYMENT, "PAY-4012"), requested=["cascade", "change"])
    s = state(correlation=correlation(), log_findings=suggested)
    assert select_specialists(s, SKEW_MS) == ["knowledge_search"]


def test_a_matching_suggestion_is_noted_in_the_reason() -> None:
    suggested = findings(cluster(PAYMENT, "PAY-4012"), requested=["change"])
    s = state(correlation=correlation(changes=["CHG-311"]), log_findings=suggested)
    assert specialist_reasons(s, SKEW_MS)["change_analyzer"].endswith(
        "also suggested by log analysis"
    )


def test_both_specialists_can_run_in_one_step() -> None:
    s = state(correlation=correlation("cascading", changes=["CHG-311"]))
    assert select_specialists(s, SKEW_MS) == ["cascade_analyzer", "change_analyzer"]


# ------------------------------------------------------------------ search and verify loops
def test_search_expands_once_then_solves() -> None:
    miss = KnowledgeResult(query_text="q", query_codes=[], relevant=False)
    assert route_after_search(state(knowledge=miss)) == "expand"
    spent = Budget(search_attempts=2)
    assert route_after_search(state(knowledge=miss, budget=spent)) == "solve"


def test_regeneration_happens_once_and_only_with_calls_left() -> None:
    revise = VerificationResult(verdict="revise")
    assert route_after_verify(state(report=report(), verification=revise)) == "regenerate"
    used = Budget(regenerations=1)
    assert route_after_verify(state(report=report(), verification=revise, budget=used)) != (
        "regenerate"
    )
    broke = Budget(llm_calls_used=5)
    assert route_after_verify(state(report=report(), verification=revise, budget=broke)) != (
        "regenerate"
    )


# ------------------------------------------------------------------ review triggers
def test_a_confident_single_cause_needs_no_review() -> None:
    s = state(report=report(), correlation=correlation(), log_findings=CHAIN)
    assert review_reasons(s, 0.6) == []


def test_a_second_change_before_onset_asks_for_review() -> None:  # TC-06, fault + gateway deploy
    two_changes = ChangeReport(
        candidates=[change(PAYMENT, "high", "CHG-1"), change(GATEWAY, "low", "CHG-2")]
    )
    s = state(report=report(), correlation=correlation(), change=two_changes, log_findings=CHAIN)
    assert review_reasons(s, 0.6) == [
        "a change shortly before onset on api-gateway, which also failed: chg:CHG-2"
    ]


def test_a_change_on_a_service_that_did_not_fail_is_not_competing() -> None:
    # The change analyser also looks at services the model only pointed at.
    quiet_gateway = findings(cluster(PAYMENT, "PAY-4012"), cluster(ORDER, "ORD-5003"))
    two_changes = ChangeReport(
        candidates=[change(PAYMENT, "high", "CHG-1"), change(GATEWAY, "low", "CHG-2")]
    )
    assert competing_evidence(quiet_gateway, correlation(), two_changes) == []


def test_a_lone_change_on_a_failing_caller_is_still_competing() -> None:  # misleading deploy
    gateway_deploy = ChangeReport(candidates=[change(GATEWAY, "low", "CHG-2")])
    assert competing_evidence(CHAIN, correlation(), gateway_deploy) == [
        "a change shortly before onset on api-gateway, which also failed: chg:CHG-2"
    ]


def test_errors_outside_the_failure_chain_ask_for_review() -> None:  # TC-06, two faults
    origin_redis = correlation().model_copy(update={"origin_service": ServiceId.REDIS_CACHE})
    two_faults = findings(
        cluster(ServiceId.REDIS_CACHE, "REDIS-2001"),
        cluster(ServiceId.INVENTORY_SERVICE, "INV-5031"),
        cluster(PAYMENT, "PAY-4290"),  # payment-service does not depend on redis-cache
    )
    assert competing_evidence(two_faults, origin_redis, None) == [
        "errors outside the failure chain: PAY-4290 on payment-service"
    ]


def test_errors_on_callers_benign_codes_and_uncoded_lines_are_not_competing() -> None:
    callers = findings(
        cluster(PAYMENT, "PAY-4012"),
        cluster(ORDER, "ORD-5003"),
        cluster(ServiceId.AUTH_SERVICE, "AUTH-4012"),  # benign
        cluster(ServiceId.INVENTORY_SERVICE, None),
    )
    assert competing_evidence(callers, correlation(), ChangeReport()) == []


def test_an_unclear_or_multiple_origin_asks_for_review() -> None:
    # The 0.6 cap for these patterns equals the threshold, so the cap alone sends nothing.
    for pattern, wording in (("unclear", "unclear"), ("multiple_independent", "multiple")):
        s = state(report=report(), correlation=correlation(pattern), log_findings=CHAIN)
        reasons = review_reasons(s, 0.6)
        assert len(reasons) == 1 and wording in reasons[0]


def test_a_busy_window_that_was_cut_short_asks_for_review() -> None:
    cut_logs = CHAIN.model_copy(update={"truncated": True})
    cut_spans = correlation().model_copy(update={"truncated": True})
    for s in (
        state(report=report(), correlation=correlation(), log_findings=cut_logs),
        state(report=report(), correlation=cut_spans, log_findings=CHAIN),
    ):
        assert review_reasons(s, 0.6) == ["busy window: not every log line was read"]


def test_a_fault_older_than_the_logs_read_asks_for_review_in_plain_words() -> None:
    older = CHAIN.model_copy(update={"started_earlier": True})
    s = state(report=report(), correlation=correlation(), log_findings=older)
    (reason,) = review_reasons(s, 0.6)
    assert "may have begun earlier" in reason
    assert "may have started earlier" in plain_reason(reason)


def test_pasted_lines_without_a_time_ask_for_review_in_plain_words() -> None:
    s = state(report=report(), correlation=correlation(), log_findings=CHAIN)
    assert review_reasons(s, 0.6) == []
    (reason,) = review_reasons(s.model_copy(update={"pasted_without_time": True}), 0.6)
    assert "unclear which failure came first" in plain_reason(reason)


def test_added_lines_from_outside_the_window_ask_for_review_in_plain_words() -> None:
    later = CHAIN.model_copy(update={"window_start": CHAIN.window_end})
    assert later.outside_window() and not CHAIN.outside_window()
    s = state(report=report(), correlation=correlation(), log_findings=later)
    (reason,) = review_reasons(s, 0.6)
    assert "belong to this incident" in plain_reason(reason)


def test_unknown_reports_are_not_also_flagged_for_competing_evidence() -> None:
    two_changes = ChangeReport(candidates=[change(GATEWAY, "low", "CHG-2")])
    s = state(
        report=report(RootCauseCategory.UNKNOWN), correlation=correlation(), change=two_changes
    )
    assert review_reasons(s, 0.6) == ["root cause unknown"]


def test_a_model_report_whose_fact_check_did_not_run_asks_for_review() -> None:
    unchecked = VerificationResult(verdict="ok", llm_checked=False)
    s = state(
        report=report(), correlation=correlation(), log_findings=CHAIN, verification=unchecked
    )
    (reason,) = review_reasons(s, 0.6)
    assert route_after_verify(s) == "review"
    assert plain_reason(reason) == "the AI's answer was not fact-checked"
    checked = unchecked.model_copy(update={"llm_checked": True})
    assert route_after_verify(s.model_copy(update={"verification": checked})) == "final"
    # A report built by fixed rules has no model text to check.
    by_rules = report().model_copy(update={"deterministic": True})
    assert review_reasons(s.model_copy(update={"report": by_rules}), 0.6) == []


def test_a_report_that_moves_the_origin_asks_for_review_and_names_both() -> None:
    moved = report().model_copy(update={"origin_service": ORDER})
    s = state(report=moved, correlation=correlation(), log_findings=CHAIN)
    (reason,) = review_reasons(s, 0.6)
    assert route_after_verify(s) == "review"
    words = plain_reason(reason)
    assert words != reason and "order-service" in words and "payment-service" in words
    # With no origin from the logs there is nothing to disagree with.
    unknown = correlation().model_copy(update={"origin_service": None})
    assert review_reasons(s.model_copy(update={"correlation": unknown}), 0.6) == []


def test_callers_of_follows_dependencies_upwards() -> None:
    assert callers_of(ServiceId.REDIS_CACHE) == {
        ServiceId.AUTH_SERVICE,
        ServiceId.INVENTORY_SERVICE,
        ServiceId.ORDER_SERVICE,
        GATEWAY,
    }
    assert callers_of(GATEWAY) == set()
