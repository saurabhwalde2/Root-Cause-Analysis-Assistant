"""Verifier: does the report stay inside the evidence?

Always (deterministic):
- every cited ID must have been shown to the solution in this run (no fabricated citations);
- a non-UNKNOWN report must cite at least one valid reference;
- the category must be grounded: some retrieved, relevant knowledge-base document must carry
  that category. The model's general knowledge is not evidence.
Optionally (one LLM call, if the report is not UNKNOWN and budget allows): which sentences of
the summary and reasoning the evidence does not support.

The verdict is applied to the report by `apply_verification` at finalize time.
"""

import re

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.log_analysis import digest
from rca.agents.prompts import load_prompt
from rca.agents.solution import citable_refs
from rca.schemas.findings import CorrelationReport, Hypothesis, LogFindings
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.llm import GroundingLLM
from rca.schemas.report import RootCauseReport
from rca.schemas.state import VerificationResult
from rca.security.guards import untrusted
from rca.taxonomy import RootCauseCategory

AGENT = "verifier"
UNSUPPORTED_CAP = 0.4
_REF = re.compile(r"\b(?:kb:[A-Z]+-[\w-]+#c\d+|log:\d+|chg:CHG-\d+)")


def cited_refs(report: RootCauseReport) -> list[str]:
    text = " ".join([report.summary, *report.reasoning_steps])
    return list(dict.fromkeys([*report.evidence_refs, *_REF.findall(text)]))


def grounded_category(report: RootCauseReport, knowledge: KnowledgeResult) -> bool:
    if report.root_cause_category == RootCauseCategory.UNKNOWN:
        return True
    if not knowledge.relevant:
        return False
    if knowledge.origin_code and not knowledge.origin_code_known:
        return False
    return any(h.category == report.root_cause_category.value for h in knowledge.hits)


def run(
    report: RootCauseReport,
    findings: LogFindings,
    corr: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None = None,
    regenerations_left: int = 0,
    previous: VerificationResult | None = None,
) -> VerificationResult:
    allowed = set(citable_refs(findings, corr, knowledge, change))
    cited = cited_refs(report)
    invalid = [r for r in cited if r not in allowed]
    valid = [r for r in cited if r in allowed]
    is_unknown = report.root_cause_category == RootCauseCategory.UNKNOWN
    has_evidence = is_unknown or bool(valid)
    grounded = grounded_category(report, knowledge)
    notes: list[str] = []
    if invalid:
        notes.append(f"cited references not shown to the model: {', '.join(invalid)}")
    if not grounded:
        notes.append(
            f"{report.root_cause_category.value} is not supported by any retrieved "
            "knowledge-base document"
        )

    unsupported: list[str] = []
    llm_checked = False
    if not is_unknown and not report.deterministic and ctx.can_call():
        try:
            unsupported = _llm_check(report, findings, corr, knowledge, ctx, change)
            llm_checked = True
        except FALLBACK_ERRORS as exc:
            notes.append(f"grounding check skipped: {type(exc).__name__}")
    if not llm_checked and previous and previous.unsupported_claims:
        # No budget to re-check: earlier findings stand while the claim is still in the report.
        text = " ".join([report.summary, *report.reasoning_steps]).lower()
        unsupported = [c for c in previous.unsupported_claims if _still_present(c, text)]
        if unsupported:
            notes.append("unsupported claims from the previous check are still present")

    if (invalid or unsupported) and regenerations_left > 0:
        verdict = "revise"
    elif invalid or unsupported or not has_evidence or not grounded:
        verdict = "needs_human"
    else:
        verdict = "ok"
    return VerificationResult(
        verdict=verdict,
        invalid_refs=invalid,
        category_grounded=grounded,
        has_evidence=has_evidence,
        unsupported_claims=unsupported[:5],
        llm_checked=llm_checked,
        notes=notes,
    )


def _changes_block(change: ChangeReport | None) -> list[str]:
    if not change or not change.candidates:
        return []
    lines = "\n".join(f"[{c.ref_id}] {c.service.value}: {c.summary}" for c in change.candidates)
    return [f"<changes>\n{lines}\n</changes>"]


def _still_present(claim: str, text: str) -> bool:
    words = [w for w in claim.lower().split() if len(w) > 3]
    return bool(words) and sum(w in text for w in words) / len(words) >= 0.6


def _llm_check(
    report: RootCauseReport,
    findings: LogFindings,
    corr: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None = None,
) -> list[str]:
    prompt = load_prompt(AGENT)
    parts = [
        untrusted("log_digest", digest(findings)),
        "<timeline>\n"
        + "\n".join(f"{t.service.value} {t.signal} [{t.ref_id}]" for t in corr.timeline)
        + "\n</timeline>",
        f"<correlation>origin {corr.origin_service.value if corr.origin_service else 'unknown'}"
        f", fails first in {corr.origin_share:.0%} of failing requests, pattern {corr.pattern}"
        "</correlation>",
        *_changes_block(change),
        *[untrusted("evidence", f'id="{h.ref_id}" {h.content}') for h in knowledge.hits],
        "<report>\nCategory: "
        + report.root_cause_category.value
        + "\nSummary: "
        + report.summary
        + "\nReasoning:\n"
        + "\n".join(report.reasoning_steps)
        + "\n</report>",
        "Task: list the report's unsupported claims and give a verdict.",
    ]
    result = ctx.llm(
        AGENT,
        task=f"{AGENT}.grounding",
        system=prompt.system,
        user_parts=parts,
        schema=GroundingLLM,
        thinking="low",
        prompt_version=prompt.version,
    )
    data: GroundingLLM = result.data
    if data.verdict == "supported":
        return []
    return [c.strip()[:300] for c in data.unsupported_claims if c.strip()]


def apply_verification(report: RootCauseReport, v: VerificationResult) -> RootCauseReport:
    """The report the engineer sees: invalid refs removed, ungrounded category demoted, caps."""
    update: dict = {}
    if v.invalid_refs:
        bad = set(v.invalid_refs)
        update["evidence_refs"] = [r for r in report.evidence_refs if r not in bad]
    if not v.category_grounded and report.root_cause_category != RootCauseCategory.UNKNOWN:
        guess = Hypothesis(
            statement=f"Model suggested {report.root_cause_category.value}, but no retrieved "
            "knowledge-base document supports it",
            category=report.root_cause_category,
            origin_service=report.origin_service,
            supporting_refs=[],
            score=min(report.confidence, 0.5),
        )
        update["root_cause_category"] = RootCauseCategory.UNKNOWN
        update["alternative_hypotheses"] = [guess, *report.alternative_hypotheses][:2]
        update["confidence"] = min(report.confidence, 0.5)
    if v.verdict == "needs_human" and (v.invalid_refs or v.unsupported_claims):
        update["confidence"] = min(update.get("confidence", report.confidence), UNSUPPORTED_CAP)
    return report.model_copy(update=update) if update else report
