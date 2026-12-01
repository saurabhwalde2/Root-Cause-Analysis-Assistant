"""Scoring one run against its label, and rendering the report, without a database."""

from datetime import UTC, datetime

from rca.eval.report import EvalMeta, render_markdown
from rca.eval.scoring import score_run
from rca.schemas.findings import CorrelationReport, LogFindings, TimelineEntry
from rca.schemas.knowledge import KbHit, KnowledgeResult
from rca.schemas.report import FixStep, RootCauseReport
from rca.schemas.state import VerificationResult
from rca.taxonomy import RootCauseCategory, ServiceId

NOW = datetime(2026, 11, 2, 10, 41, tzinfo=UTC)
PAYMENT = ServiceId.PAYMENT_SERVICE
LABEL = {
    "incident_id": "INC-2253",
    "difficulty": "known",
    "root_cause_category": "DB_POOL_EXHAUSTION",
    "acceptable_categories": [],
    "origin_service": "payment-service",
    "key_fix_actions": ["restore DB_POOL_MAX", "restart payment pods"],
    "relevant_doc_ids": ["KI-007", "PM-2025-004"],
}


def _hit(doc_id: str) -> KbHit:
    """A DB-pool known-issue hit for `doc_id`."""
    return KbHit(
        chunk_id=f"{doc_id}#c1",
        doc_id=doc_id,
        doc_type="known_issue",
        title=doc_id,
        category="DB_POOL_EXHAUSTION",
        content="...",
        cosine=0.88,
        rrf=0.05,
        code_match=True,
        doc_codes=["PAY-4012"],
    )


def _run(model_refs: list[str]) -> dict:
    """A finished run as get_run returns it, citing `model_refs`."""
    findings = LogFindings(
        window_start=NOW, window_end=NOW, total_events=10, error_events=5, clusters=[]
    )
    correlation = CorrelationReport(
        origin_service=PAYMENT,
        origin_share=1.0,
        pattern="single",
        first_error_at=NOW,
        timeline=[TimelineEntry(ts=NOW, service=PAYMENT, signal="PAY-4012", ref_id="log:7")],
    )
    knowledge = KnowledgeResult(
        query_text="q",
        query_codes=["PAY-4012"],
        relevant=True,
        top_cosine=0.88,
        hits=[_hit("KI-007"), _hit("RB-DB-01")],
    )
    report = RootCauseReport(
        root_cause_category=RootCauseCategory.DB_POOL_EXHAUSTION,
        origin_service=PAYMENT,
        summary="Pool exhausted.",
        reasoning_steps=["payment-service fails first"],
        confidence=0.9,
        evidence_refs=model_refs,
        recommended_fix=[FixStep(order=1, action="Restart payment pods", risk="low")],
    )

    def output(**models: object) -> dict:
        """Step outputs as the repository stores them (JSON-ready dicts)."""
        return {key: model.model_dump(mode="json") for key, model in models.items()}

    shown = report.model_copy(update={"evidence_refs": ["kb:KI-007#c1", "log:7"]})
    return {
        "run_id": "r-1",
        "status": "completed",
        "report": shown.model_dump(mode="json"),  # what the verifier let through
        "latency_ms": 6000,
        "rate_limit_wait_ms": 1000,
        "llm_calls": 4,
        "cache_hits": 1,
        "tokens_in": 3000,
        "tokens_out": 500,
        "tokens_thinking": 200,
        "steps": [
            {"output": output(log_findings=findings)},
            {"output": output(correlation=correlation)},
            {"output": output(knowledge=knowledge)},
            {"output": output(report=report)},  # the model's own answer
        ],
    }


def test_a_correct_run_is_scored_against_its_label() -> None:
    result = score_run(_run(["kb:KI-007#c1", "log:7", "kb:KI-999#c2"]), LABEL)
    assert result.top1 and result.top3 and result.origin_correct and not result.abstained
    assert result.recall_at_5 == 0.5 and result.reciprocal_rank == 1.0
    assert result.citation_validity == 2 / 3  # the model invented kb:KI-999#c2
    assert result.fix_coverage == 0.5 and result.missed_actions == ["restore DB_POOL_MAX"]
    assert result.tokens == 3700 and result.succeeded and not result.needs_review


def test_fix_coverage_reads_where_and_how_as_well_as_the_action() -> None:
    # The action alone names neither the service nor what to restore; where and how do.
    step = FixStep(
        order=1,
        action="Roll back the release.",
        where="the order-service deployment",
        how="restore the previous DB_POOL_MAX value",
        check="order errors stop",
        risk="low",
    )
    run = _run(["log:7"])
    run["report"]["recommended_fix"] = [step.model_dump(mode="json")]
    label = {**LABEL, "key_fix_actions": ["rollback order-service deploy", "restore DB_POOL_MAX"]}
    result = score_run(run, label)
    assert result.fix_coverage == 1.0 and result.missed_actions == []
    assert result.fix_steps == ["Roll back the release."]  # only the actions are displayed


def test_a_failed_run_scores_as_wrong_not_as_a_crash() -> None:
    run = {"run_id": "r-2", "status": "failed", "report": None, "steps": [], "error": "boom"}
    result = score_run(run, LABEL)
    assert not result.top1 and not result.succeeded and result.predicted_category == "-"


def test_the_report_has_every_section_and_lists_failures() -> None:
    good = score_run(_run(["kb:KI-007#c1"]), LABEL)
    bad = score_run(
        {"run_id": "r-2", "status": "failed", "report": None, "steps": [], "error": "boom"}, LABEL
    )
    meta = EvalMeta(
        eval_run_id="dev-x-llm",
        split="dev",
        mode="LLM",
        started_at="now",
        commit="abc123",
        models="m",
        settings={"tau": 0.8},
        llm_calls_sent=9,
        llm_requests=8,
        valid_first_try=7,
        repaired=1,
    )
    text = render_markdown([good, bad], meta)
    for heading in ("## Overall", "## By difficulty", "## Failures", "## Every incident"):
        assert heading in text
    assert "| Top-1 (strict) | 1/2 = 50%" in text
    assert "| Schema valid, first try | 7/8 = 88%" in text  # per logical request, not per row
    assert "| Schema valid after one repair | 8/8 = 100%" in text
    assert "requests sent to the model: 9 (for 8 answered logical requests)" in text
    assert "| 0.9–1.0 | 1 | 1/1 | 0.90 | 0/1 |" in text  # calibration; failed runs left out
    assert "| Unsupported claims per report | n/a |" in text
    assert "**INC-2253** (known, run `r-2`)" in text and "error: boom" in text
    assert "| INC-2253 | restore DB_POOL_MAX |" in text


def test_unsupported_claims_count_only_when_the_verifier_llm_checked() -> None:
    checked = _run(["kb:KI-007#c1"])
    verdict = VerificationResult(verdict="ok", unsupported_claims=["a", "b"], llm_checked=True)
    checked["steps"].append({"output": {"verification": verdict.model_dump(mode="json")}})
    assert score_run(checked, LABEL).unsupported_claims == 2
    unchecked = _run(["kb:KI-007#c1"])
    plain = VerificationResult(verdict="ok", unsupported_claims=[], llm_checked=False)
    unchecked["steps"].append({"output": {"verification": plain.model_dump(mode="json")}})
    assert score_run(unchecked, LABEL).unsupported_claims is None
    assert score_run(_run(["kb:KI-007#c1"]), LABEL).unsupported_claims is None
