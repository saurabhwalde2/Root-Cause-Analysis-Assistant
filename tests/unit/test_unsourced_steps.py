"""Fix steps with no document behind them: rule-based first checks, and the model's own steps.

No logs gives fixed first checks and never calls the model. A step the model wrote without a
source is checked against the evidence like the summary is, and flagged when nothing backs it.
The report page says where each step comes from and why the model was or was not used.
"""

from datetime import UTC, datetime, timedelta

import pytest
from tests.agent_fakes import FakeTools, make_ctx
from tests.fakes import FakeLLMGateway

from rca.agents import fallback, log_analysis, verifier
from rca.schemas.findings import CorrelationReport, TimelineEntry
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.schemas.knowledge import KnowledgeResult
from rca.schemas.llm import GroundingLLM
from rca.schemas.report import FixStep, RootCauseReport
from rca.taxonomy import RootCauseCategory, ServiceId, Severity
from rca.tools.log_tools import ClusterRow, ErrorSummary
from rca.ui.report_view import had_no_logs, model_note, step_origin
from rca.ui.text import plain_reason

REPORTED_AT = datetime(2026, 11, 2, 10, 41, tzinfo=UTC)
INCIDENT = IncidentInput(
    incident_id="INC-2041",
    title="Checkout failing with 502",
    symptom="since ~10:42 UTC",
    severity=Severity.SEV2,
    reported_at=REPORTED_AT,
    affected_services=[ServiceId.PAYMENT_SERVICE],
    window=TimeWindow(
        start=REPORTED_AT - timedelta(minutes=30), end=REPORTED_AT + timedelta(minutes=10)
    ),
)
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
EMPTY = ErrorSummary(total_events=0, error_events=0, clusters=[], latency=[])
FINDINGS = log_analysis.run(INCIDENT, make_ctx(FakeTools({"get_error_summary": SUMMARY})))
CORRELATION = CorrelationReport(
    origin_service=ServiceId.PAYMENT_SERVICE,
    origin_share=0.93,
    pattern="cascading",
    first_error_at=REPORTED_AT,
    timeline=[
        TimelineEntry(
            ts=REPORTED_AT,
            service=ServiceId.PAYMENT_SERVICE,
            signal="PAY-4012",
            ref_id="log:88123",
        )
    ],
    traces_examined=40,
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


def own_steps_report() -> RootCauseReport:
    """An UNKNOWN report the model wrote: step 1 cites a document, steps 2 and 3 do not."""
    return RootCauseReport(
        root_cause_category=RootCauseCategory.UNKNOWN,
        origin_service=ServiceId.PAYMENT_SERVICE,
        summary="payment-service fails first; no known problem matches.",
        reasoning_steps=["payment-service logs PAY-4012 first [log:88123]"],
        confidence=0.4,
        evidence_refs=["log:88123"],
        recommended_fix=[
            FixStep(order=1, action="Raise the pool size", risk="low", source_ref="kb:KI-7#c1"),
            FixStep(order=2, action="Restart payment-service", risk="medium"),
            FixStep(order=3, action="Rotate the CDN certificate", risk="high"),
        ],
    )


def test_no_logs_gives_standard_first_checks_without_the_model() -> None:
    gateway = FakeLLMGateway({})
    ctx = make_ctx(FakeTools({"get_error_summary": EMPTY}), gateway, allowance=5)
    findings = log_analysis.run(INCIDENT, ctx)
    report = fallback.build(INCIDENT, findings, CORRELATION, NO_MATCH, ctx, "no log lines")

    assert report.deterministic and report.root_cause_category == RootCauseCategory.UNKNOWN
    actions = [step.action for step in report.recommended_fix]
    assert len(actions) == 4 and "sending their logs" in actions[0]
    assert all(step.source_ref is None and step.risk == "low" for step in report.recommended_fix)
    assert all(step.where == "payment-service" for step in report.recommended_fix[::2])
    assert report.verification_steps
    assert gateway.calls == []


def test_the_model_s_own_steps_are_checked_and_flagged_even_for_an_unknown_cause() -> None:
    answer = GroundingLLM(unsupported_claims=[], verdict="supported", unsupported_steps=[1, 3, 9])
    gateway = FakeLLMGateway({"verifier.grounding": answer})
    ctx = make_ctx(FakeTools({}), gateway, allowance=1)
    report = own_steps_report()

    result = verifier.run(report, FINDINGS, CORRELATION, NO_MATCH, ctx)

    # step 1 has a document source and 9 is not a step, so only step 3 can be flagged
    assert result.llm_checked and result.unsupported_steps == [3]
    assert result.verdict == "needs_human"
    sent = gateway.calls[0]["user_parts"][-2]
    assert "2. Restart payment-service" in sent and "Source: kb:KI-7#c1" in sent
    shown = verifier.apply_verification(report, result)
    assert [step.unsupported for step in shown.recommended_fix] == [False, False, True]
    assert shown.confidence == report.confidence  # a doubtful step does not lower the cause


@pytest.mark.parametrize("verdict", ["partially", "unsupported"])
def test_a_failed_fact_check_that_names_no_claim_goes_to_a_human(verdict: str) -> None:
    answer = GroundingLLM(unsupported_claims=[" "], verdict=verdict)
    gateway = FakeLLMGateway({"verifier.grounding": answer})
    ctx = make_ctx(FakeTools({}), gateway, allowance=1)

    result = verifier.run(own_steps_report(), FINDINGS, CORRELATION, NO_MATCH, ctx)

    assert result.llm_checked and result.verdict == "needs_human"
    assert any("named no claim" in note for note in result.notes)


@pytest.mark.parametrize(
    ("claims", "regenerations_left", "verdict", "confidence"),
    [
        (["the pool was resized"], 1, "revise", 0.5),
        (["the pool was resized"], 0, "needs_human", verifier.UNSUPPORTED_CAP),
        ([], 1, "ok", 0.5),
        ([" "], 1, "ok", 0.5),
    ],
)
def test_a_claim_counts_even_if_the_fact_check_says_supported(
    claims: list[str], regenerations_left: int, verdict: str, confidence: float
) -> None:
    answer = GroundingLLM(unsupported_claims=claims, verdict="supported")
    gateway = FakeLLMGateway({"verifier.grounding": answer})
    ctx = make_ctx(FakeTools({}), gateway, allowance=1)
    report = own_steps_report().model_copy(update={"confidence": 0.5})

    result = verifier.run(
        report,
        FINDINGS,
        CORRELATION,
        NO_MATCH,
        ctx,
        regenerations_left=regenerations_left,
    )

    assert result.verdict == verdict
    assert result.unsupported_claims == [claim for claim in claims if claim.strip()]
    assert verifier.apply_verification(report, result).confidence == confidence


def test_a_report_built_by_rules_is_not_sent_to_the_model_check() -> None:
    gateway = FakeLLMGateway({})
    report = own_steps_report().model_copy(update={"deterministic": True})
    result = verifier.run(
        report, FINDINGS, CORRELATION, NO_MATCH, make_ctx(FakeTools({}), gateway, allowance=1)
    )
    assert gateway.calls == [] and not result.llm_checked and result.unsupported_steps == []


def test_review_reasons_read_as_plain_words() -> None:
    assert plain_reason("confidence 0.20 < 0.6") == (
        "the assistant is not sure enough of its answer"
    )
    assert plain_reason("root cause unknown") == "the cause is not known"
    assert plain_reason("SEV1 incident") == "this is a critical (SEV1) incident"
    assert plain_reason(
        "a change shortly before onset on order-service, which also failed: chg:CHG-7"
    ) == ("order-service was changed shortly before the problem, and it failed too")
    assert plain_reason("something new") == "something new"


def run_page(report: dict, total_events: int) -> dict:
    """A run as the API returns it, with a log analysis step that read `total_events` lines."""
    step = {"agent": "log_analysis", "output": {"log_findings": {"total_events": total_events}}}
    return {"report": report, "steps": [{"agent": "intake_guard", "output": {}}, step]}


def test_the_page_says_why_the_model_was_not_used() -> None:
    no_logs = run_page({"root_cause_category": "UNKNOWN", "reasoning_steps": []}, 0)
    assert had_no_logs(no_logs) and "there were no logs" in model_note(no_logs)

    matched = {
        "root_cause_category": "DB_POOL_EXHAUSTION",
        "reasoning_steps": ["x", "Produced without the LLM: no LLM budget"],
    }
    note = model_note(run_page(matched, 900))
    assert "turned off or had no AI requests left" in note
    assert "closest matching known problem" in note

    unmatched = {
        "root_cause_category": "UNKNOWN",
        "reasoning_steps": ["Produced without the LLM: LLMUnavailable"],
    }
    note = model_note(run_page(unmatched, 900))
    assert "did not answer" in note and "No known problem matched" in note
    assert "closest matching" not in note


def test_each_unsourced_step_says_where_it_comes_from() -> None:
    assert step_origin({"source_ref": "kb:KI-7#c1"}, deterministic=False) is None
    assert step_origin({"source_ref": None}, deterministic=True) == ("Standard first check", "gray")
    assert step_origin({}, deterministic=False) == (
        "AI suggestion, not from any document",
        "orange",
    )
