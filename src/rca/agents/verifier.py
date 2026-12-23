"""Verifier: does the report stay inside the evidence?

Always checked, in code:

* every cited ID was shown to the solution in this run (no fabricated citations);
* a report that names a category cites at least one valid reference;
* the category is grounded: some retrieved, relevant knowledge-base document carries it. The
  model's general knowledge is not evidence.

Optionally (one LLM call, if the model wrote the report and budget allows): which sentences of
the summary and reasoning the evidence does not support, and which fix steps without a document
source the evidence does not support. UNKNOWN reports are checked too: that is where the model
writes fix steps of its own.

The verdict is applied to the report by `apply_verification` when the run is finalised.
"""

import re

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.log_analysis import digest
from rca.agents.prompts import load_prompt
from rca.agents.solution import citable_refs
from rca.schemas.evidence import REF_ID
from rca.schemas.findings import CorrelationReport, Hypothesis, LogFindings
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.llm import GroundingLLM
from rca.schemas.report import RootCauseReport
from rca.schemas.state import VerificationResult
from rca.security.guards import untrusted
from rca.taxonomy import RootCauseCategory

AGENT = "verifier"
UNSUPPORTED_CAP = 0.4  # confidence ceiling when claims remain unsupported after regeneration
UNGROUNDED_CAP = 0.5  # confidence ceiling when a guessed category is demoted to UNKNOWN
_REFERENCE = re.compile(rf"\b{REF_ID}")


def cited_refs(report: RootCauseReport) -> list[str]:
    """References listed in the report, plus any written inline in its summary or reasoning."""
    text = " ".join([report.summary, *report.reasoning_steps])
    return list(dict.fromkeys([*report.evidence_refs, *_REFERENCE.findall(text)]))


def grounded_category(report: RootCauseReport, knowledge: KnowledgeResult) -> bool:
    """True if a retrieved, relevant knowledge-base document carries the report's category."""
    if report.root_cause_category == RootCauseCategory.UNKNOWN:
        return True
    if not knowledge.relevant:
        return False
    if knowledge.origin_code and not knowledge.origin_code_known:
        return False
    return any(hit.category == report.root_cause_category.value for hit in knowledge.hits)


def run(
    report: RootCauseReport,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None = None,
    regenerations_left: int = 0,
    previous: VerificationResult | None = None,
) -> VerificationResult:
    """Check the report's citations and grounding, and decide: ok, revise or needs_human."""
    allowed = set(citable_refs(findings, correlation, knowledge, change))
    cited = cited_refs(report)
    invalid_refs = [ref for ref in cited if ref not in allowed]
    is_unknown = report.root_cause_category == RootCauseCategory.UNKNOWN
    has_evidence = is_unknown or any(ref in allowed for ref in cited)
    grounded = grounded_category(report, knowledge)

    notes: list[str] = []
    if invalid_refs:
        notes.append(f"cited references not shown to the model: {', '.join(invalid_refs)}")
    if not grounded:
        notes.append(
            f"{report.root_cause_category.value} is not supported by any retrieved "
            "knowledge-base document"
        )

    unsupported, unsupported_steps, llm_checked, unexplained = _unsupported_claims(
        report, findings, correlation, knowledge, ctx, change, previous, notes
    )
    if unsupported_steps:
        notes.append(
            "fix steps not backed by the evidence: "
            + ", ".join(str(number) for number in unsupported_steps)
        )

    if unexplained:
        notes.append("the fact check did not support the report but named no claim")

    # A step without evidence is flagged for the reviewer, not rewritten: the cause may still be
    # right, and the regeneration feedback covers claims and citations only.
    if unexplained:  # nothing to tell the model to rewrite, so a human decides
        verdict = "needs_human"
    elif (invalid_refs or unsupported) and regenerations_left > 0:
        verdict = "revise"
    elif invalid_refs or unsupported or unsupported_steps or not has_evidence or not grounded:
        verdict = "needs_human"
    else:
        verdict = "ok"
    return VerificationResult(
        verdict=verdict,
        invalid_refs=invalid_refs,
        category_grounded=grounded,
        has_evidence=has_evidence,
        unsupported_claims=unsupported[:5],
        unsupported_steps=unsupported_steps,
        llm_checked=llm_checked,
        notes=notes,
    )


def _unsupported_claims(
    report: RootCauseReport,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None,
    previous: VerificationResult | None,
    notes: list[str],
) -> tuple[list[str], list[int], bool, bool]:
    """Ask the model what lacks support.

    Returns the claims, the step numbers, whether the model checked, and whether it withheld
    support without naming a claim or step.

    A report built without the model is not checked: its text and steps come from fixed rules
    or from a document's own Resolution section.
    """
    if not report.deterministic and ctx.can_call():
        try:
            claims, steps, supported = _ask_model(
                report, findings, correlation, knowledge, ctx, change
            )
            return claims, steps, True, not (supported or claims or steps)
        except FALLBACK_ERRORS as exc:
            notes.append(f"grounding check skipped: {type(exc).__name__}")

    if previous and previous.unsupported_claims:
        # No budget to re-check: earlier findings stand while the claim is still in the report.
        report_text = " ".join([report.summary, *report.reasoning_steps]).lower()
        still_there = [
            claim for claim in previous.unsupported_claims if _still_present(claim, report_text)
        ]
        if still_there:
            notes.append("unsupported claims from the previous check are still present")
        return still_there, [], False, False
    return [], [], False, False


def _ask_model(
    report: RootCauseReport,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None,
) -> tuple[list[str], list[int], bool]:
    """One model call: the claims and unsourced fix steps without support, and if it supports
    the report."""
    prompt = load_prompt(AGENT)
    origin = correlation.origin_service.value if correlation.origin_service else "unknown"
    timeline = "\n".join(
        f"{entry.service.value} {entry.signal} [{entry.ref_id}]" for entry in correlation.timeline
    )
    report_text = (
        f"Category: {report.root_cause_category.value}\nSummary: {report.summary}\n"
        "Reasoning:\n" + "\n".join(report.reasoning_steps) + _steps_block(report)
    )
    parts = [
        untrusted("log_digest", digest(findings)),
        f"<timeline>\n{timeline}\n</timeline>",
        f"<correlation>origin {origin}, {correlation.failure_share()}, "
        f"pattern {correlation.pattern}</correlation>",
        *_changes_block(change),
        *[
            untrusted("evidence", f'id="{hit.ref_id}" {hit.content}')
            for hit in knowledge.shown_hits
        ],
        untrusted("report", report_text),
        "Task: list the report's unsupported claims and fix steps, and give a verdict.",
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
    answer: GroundingLLM = result.data
    # A step taken from a shown document is grounded by that document (checked in code when
    # the report was built), so only steps of the model's own can be flagged.
    own_steps = {step.order for step in report.recommended_fix if not step.source_ref}
    steps = sorted({number for number in answer.unsupported_steps if number in own_steps})
    # A named claim counts even if the verdict says "supported": the two can disagree.
    claims = [claim.strip()[:300] for claim in answer.unsupported_claims if claim.strip()]
    return claims, steps, answer.verdict == "supported"


def _steps_block(report: RootCauseReport) -> str:
    """The fix steps for the grounding check, each with its document source or none."""
    if not report.recommended_fix:
        return ""
    lines = [
        f"{step.order}. {step.action} Where: {step.where or '-'}. How: {step.how or '-'}. "
        f"Source: {step.source_ref or 'none'}"
        for step in report.recommended_fix
    ]
    return "\nFix steps:\n" + "\n".join(lines)


def _changes_block(change: ChangeReport | None) -> list[str]:
    """The change candidates as a prompt section, or nothing."""
    if not change or not change.candidates:
        return []
    lines = "\n".join(
        f"[{candidate.ref_id}] {candidate.service.value}: {candidate.summary}"
        for candidate in change.candidates
    )
    return [untrusted("changes", lines)]


def _still_present(claim: str, report_text: str) -> bool:
    """Roughly: are most of the claim's meaningful words still in the report?"""
    words = [word for word in claim.lower().split() if len(word) > 3]
    return bool(words) and sum(word in report_text for word in words) / len(words) >= 0.6


def apply_verification(report: RootCauseReport, result: VerificationResult) -> RootCauseReport:
    """The report the engineer sees: invalid refs removed, ungrounded category demoted, caps."""
    changes: dict = {}
    if result.invalid_refs:
        invalid = set(result.invalid_refs)
        changes["evidence_refs"] = [ref for ref in report.evidence_refs if ref not in invalid]

    if not result.category_grounded and report.root_cause_category != RootCauseCategory.UNKNOWN:
        guess = Hypothesis(
            statement=(
                f"Model suggested {report.root_cause_category.value}, but no retrieved "
                "knowledge-base document supports it"
            ),
            category=report.root_cause_category,
            origin_service=report.origin_service,
            supporting_refs=[],
            score=min(report.confidence, UNGROUNDED_CAP),
        )
        changes["root_cause_category"] = RootCauseCategory.UNKNOWN
        changes["alternative_hypotheses"] = [guess, *report.alternative_hypotheses][:2]
        changes["confidence"] = min(report.confidence, UNGROUNDED_CAP)

    if result.verdict == "needs_human" and (result.invalid_refs or result.unsupported_claims):
        current = changes.get("confidence", report.confidence)
        changes["confidence"] = min(current, UNSUPPORTED_CAP)
    if result.unsupported_steps:
        flagged = set(result.unsupported_steps)
        changes["recommended_fix"] = [
            step.model_copy(update={"unsupported": True}) if step.order in flagged else step
            for step in report.recommended_fix
        ]
    return report.model_copy(update=changes) if changes else report
