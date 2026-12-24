"""Score one finished run against its ground-truth label (pure: no database, no model).

A run is the dict `RCAService.get_run` returns. What the agents saw (findings, correlation,
knowledge, changes) is rebuilt from the step outputs, so citations can be checked against
exactly what the solution agent was shown.
"""

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from rca.agents.solution import citable_refs
from rca.agents.verifier import cited_refs
from rca.eval.metrics import (
    UNKNOWN,
    action_matched,
    citation_validity,
    fix_coverage,
    recall_at_k,
    reciprocal_rank,
    top1_correct,
    top3_correct,
)
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.report import RootCauseReport
from rca.schemas.state import VerificationResult

NO_ANSWER = "-"  # the run failed before producing a report


@dataclass
class IncidentResult:
    """Everything the report needs about one incident, scored."""

    incident_id: str
    difficulty: str
    run_id: str
    status: str  # before any automatic approval
    true_category: str
    true_origin: str | None
    predicted_category: str
    predicted_origin: str | None
    alternatives: list[str]
    confidence: float
    top1: bool
    top3: bool
    origin_correct: bool
    abstained: bool
    recall_at_5: float
    reciprocal_rank: float
    citation_validity: float  # of the model's own answer, before the verifier strips anything
    fix_coverage: float
    unsupported_claims: int | None  # after regeneration; None if the LLM check didn't run
    deterministic: bool
    used_fallback: bool
    latency_ms: int
    wait_ms: int
    llm_calls: int
    cache_hits: int
    tokens: int
    evidence: list[str] = field(default_factory=list)
    fix_steps: list[str] = field(default_factory=list)  # actions only, for display
    missed_actions: list[str] = field(default_factory=list)  # for a person to check by hand
    summary: str = ""
    error: str | None = None
    repeat: int = 1  # which repeat of the incident this is (rca-eval --repeat)
    cost_usd: float = float("nan")  # at the paid list price; set by the harness

    @property
    def succeeded(self) -> bool:
        """Completed or waiting for review, without an unhandled error."""
        return self.status in ("completed", "awaiting_review")

    @property
    def needs_review(self) -> bool:
        """True if the run was waiting for a human review."""
        return self.status == "awaiting_review"


def score_run(run: dict[str, Any], label: dict[str, Any]) -> IncidentResult:
    """Score one finished run against its ground-truth label."""
    difficulty = label["difficulty"]
    truth = label["root_cause_category"]
    report = run.get("report") or {}
    predicted = report.get("root_cause_category", NO_ANSWER)
    alternatives = [
        hypothesis["category"] for hypothesis in report.get("alternative_hypotheses", [])
    ]
    knowledge = _model(run, "knowledge", KnowledgeResult)
    retrieved_docs = [hit.doc_id for hit in knowledge.hits] if knowledge else []
    relevant_docs = label["relevant_doc_ids"]
    fix_steps = [step["action"] for step in report.get("recommended_fix", [])]
    fix_text = " ".join(_step_text(step) for step in report.get("recommended_fix", []))
    verification = _model(run, "verification", VerificationResult)

    return IncidentResult(
        incident_id=label["incident_id"],
        difficulty=difficulty,
        run_id=run["run_id"],
        status=run["status"],
        true_category=truth,
        true_origin=label["origin_service"],
        predicted_category=predicted,
        predicted_origin=report.get("origin_service"),
        alternatives=alternatives,
        confidence=float(report.get("confidence", 0.0)),
        top1=top1_correct(predicted, truth, difficulty),
        top3=top3_correct(
            predicted, alternatives, truth, label["acceptable_categories"], difficulty
        ),
        origin_correct=report.get("origin_service") == label["origin_service"],
        abstained=predicted == UNKNOWN,
        recall_at_5=recall_at_k(retrieved_docs, relevant_docs),
        reciprocal_rank=reciprocal_rank(retrieved_docs, relevant_docs),
        citation_validity=_citation_validity(run, knowledge),
        fix_coverage=fix_coverage(label["key_fix_actions"], [fix_text]),
        unsupported_claims=len(verification.unsupported_claims)
        if verification and verification.llm_checked
        else None,
        deterministic=bool(report.get("deterministic")),
        used_fallback=bool(run.get("used_fallback")),
        latency_ms=run.get("latency_ms") or 0,
        wait_ms=run.get("rate_limit_wait_ms") or 0,
        llm_calls=run.get("llm_calls") or 0,
        cache_hits=run.get("cache_hits") or 0,
        tokens=(run.get("tokens_in") or 0)
        + (run.get("tokens_out") or 0)
        + (run.get("tokens_thinking") or 0),
        evidence=report.get("evidence_refs", [])[:3],
        fix_steps=fix_steps,
        missed_actions=[
            action
            for action in label["key_fix_actions"]
            if difficulty != "unknown" and not action_matched(action, fix_text)
        ],
        summary=report.get("summary", ""),
        error=run.get("error"),
    )


def _step_text(step: dict[str, Any]) -> str:
    """A fix step as the engineer reads it: action, where and how.

    Since 2026-12-01. Scoring the action alone missed correct steps that name the service or
    the concrete change only in `where` or `how` ("Roll back the release" / "the order-service
    deployment"). Check and risk are left out: they say how to verify, not what to do.
    """
    return " ".join(filter(None, (step.get("action"), step.get("where"), step.get("how"))))


def _model[ModelT: BaseModel](run: dict[str, Any], key: str, model: type[ModelT]) -> ModelT | None:
    """The latest step output stored under `key`, rebuilt as `model` (None if never produced)."""
    for step in reversed(run["steps"]):
        output = step.get("output") or {}
        if key in output:
            return model.model_validate(output[key])
    return None


def _citation_validity(run: dict[str, Any], knowledge: KnowledgeResult | None) -> float:
    """Validity of the solution agent's last answer against what it was shown."""
    findings = _model(run, "log_findings", LogFindings)
    correlation = _model(run, "correlation", CorrelationReport)
    model_report = _model(run, "report", RootCauseReport)
    if model_report is None:
        return float("nan")
    if findings is None or correlation is None or knowledge is None:
        return citation_validity(cited_refs(model_report), [])
    change = _model(run, "change", ChangeReport)
    shown = citable_refs(findings, correlation, knowledge, change)
    return citation_validity(cited_refs(model_report), shown)
