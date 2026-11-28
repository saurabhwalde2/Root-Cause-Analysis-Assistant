"""The deterministic report: what the system says when the LLM is unavailable or not allowed.

It doubles as the evaluation baseline (`rca-eval --no-llm`), so the gap between this and the
full system is the LLM's measured contribution.

Category = the best relevant knowledge-base document's category (UNKNOWN if none is relevant
or the origin's main error code appears in no document); origin = correlation's origin;
fix steps = that document's Resolution section. Confidence is capped at 0.4; review required.
"""

import re

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import KbHit, KnowledgeResult
from rca.schemas.report import FixStep, RootCauseReport
from rca.taxonomy import SERVICES, RootCauseCategory
from rca.tools.kb_tools import KbDocView

AGENT = "fallback"
CONFIDENCE_CAP = 0.4
NO_MATCH_CONFIDENCE = 0.2


def best_hit(knowledge: KnowledgeResult) -> KbHit | None:
    """The top relevant hit that names a category, preferring an exact error-code match."""
    if not knowledge.relevant:
        return None
    if knowledge.origin_code and not knowledge.origin_code_known:
        return None  # the error the failure starts with is not documented anywhere
    candidates = [hit for hit in knowledge.hits if hit.category]
    if not candidates:
        return None
    matched = [hit for hit in candidates if hit.code_match]
    return (matched or candidates)[0]


def build(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    reason: str = "LLM not used",
) -> RootCauseReport:
    if findings.total_events == 0:
        return insufficient_data(incident, findings, reason)
    hit = best_hit(knowledge)
    origin = correlation.origin_service
    fix_steps, verification = _resolution_from_doc(hit, ctx) if hit else ([], [])
    log_refs = [
        entry.ref_id for entry in correlation.timeline if origin and entry.service == origin
    ][:2]
    refs = [hit.ref_id, *log_refs] if hit else log_refs

    where = origin.value if origin else "an unidentified service"
    if hit:
        summary = (
            f"Earliest failing dependency: {where}. Best matching known issue: "
            f"{hit.doc_id} ({hit.title})."
        )
        knowledge_step = f"Best knowledge-base match: {hit.doc_id} [{hit.ref_id}]"
    else:
        summary = (
            f"Earliest failing dependency: {where}. No knowledge-base document matches "
            "the observed errors; this may be a new problem."
        )
        knowledge_step = "No relevant knowledge-base match; category left UNKNOWN"
    reasoning = [
        f"{where} fails first in {correlation.origin_share:.0%} of failing requests "
        f"({correlation.pattern}) [{', '.join(log_refs) or 'no trace'}]",
        knowledge_step,
        f"Produced without the LLM: {reason}",
    ]
    return RootCauseReport(
        root_cause_category=RootCauseCategory(hit.category) if hit else RootCauseCategory.UNKNOWN,
        origin_service=origin,
        summary=summary[:600],
        reasoning_steps=reasoning,
        confidence=CONFIDENCE_CAP if hit else NO_MATCH_CONFIDENCE,
        evidence_refs=refs,
        recommended_fix=fix_steps,
        verification_steps=verification,
        escalate_to=SERVICES[origin].owner_team if origin else None,
        deterministic=True,
    )


def insufficient_data(
    incident: IncidentInput, findings: LogFindings, reason: str
) -> RootCauseReport:
    """UNKNOWN report for a window with no log lines, even after widening it once.

    A knowledge-base match on the ticket title alone is not evidence, so no category is given.
    """
    summary = (
        f"Insufficient data: no log lines between {findings.window_start:%Y-%m-%d %H:%M} and "
        f"{findings.window_end:%Y-%m-%d %H:%M} UTC, even after widening the window once. "
        "Check that the affected services are shipping their logs."
    )
    affected = incident.affected_services[0] if incident.affected_services else None
    return RootCauseReport(
        root_cause_category=RootCauseCategory.UNKNOWN,
        origin_service=None,
        summary=summary,
        reasoning_steps=[
            "No log lines in the analysis window, so there is nothing to correlate",
            f"Produced without the LLM: {reason}",
        ],
        confidence=NO_MATCH_CONFIDENCE,
        evidence_refs=[],
        escalate_to=SERVICES[affected].owner_team if affected else None,
        deterministic=True,
    )


def _resolution_from_doc(hit: KbHit, ctx: AgentContext) -> tuple[list[FixStep], list[str]]:
    """Fix steps from the document's Resolution section, and its Verification text."""
    doc: KbDocView | None = ctx.tools.call(AGENT, "get_kb_doc", {"doc_id": hit.doc_id}, ctx.step_id)
    if doc is None:
        return [], []
    actions = _split_steps(doc.sections.get("Resolution", ""))
    fix_steps = [
        FixStep(order=number, action=action[:300], risk="medium")
        for number, action in enumerate(actions, start=1)
    ][:6]
    verification = [doc.sections["Verification"][:300]] if "Verification" in doc.sections else []
    return fix_steps, verification


def _split_steps(text: str) -> list[str]:
    """Split a Resolution section into steps.

    A step marker ("2. ") starts the text or follows a sentence end, so "to 50. 2. Restart"
    splits after "50", not inside it. Text without numbered steps is split into sentences.
    """
    numbered = re.split(r"(?:^|(?<=[.;]))\s*\d{1,2}\.\s+", text)
    steps = [step.strip(" .") for step in numbered if step.strip(" .")]
    if len(steps) <= 1:
        sentences = re.split(r"(?<=[.;])\s+", text)
        steps = [sentence.strip() for sentence in sentences if sentence.strip()]
    return steps
