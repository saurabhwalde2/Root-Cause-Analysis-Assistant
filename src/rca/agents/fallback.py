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


def best_hit(knowledge: KnowledgeResult) -> KbHit | None:
    """The top relevant hit that names a category, preferring an exact error-code match."""
    if not knowledge.relevant:
        return None
    if knowledge.origin_code and not knowledge.origin_code_known:
        return None  # the error the failure starts with is not documented anywhere
    candidates = [h for h in knowledge.hits if h.category]
    if not candidates:
        return None
    matched = [h for h in candidates if h.code_match]
    return (matched or candidates)[0]


def build(
    inp: IncidentInput,
    findings: LogFindings,
    corr: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    reason: str = "LLM not used",
) -> RootCauseReport:
    hit = best_hit(knowledge)
    origin = corr.origin_service
    category = RootCauseCategory(hit.category) if hit else RootCauseCategory.UNKNOWN
    refs: list[str] = []
    steps: list[FixStep] = []
    verification: list[str] = []
    if hit:
        refs.append(hit.ref_id)
        doc: KbDocView | None = ctx.tools.call(
            AGENT, "get_kb_doc", {"doc_id": hit.doc_id}, ctx.step_id
        )
        if doc:
            steps = [
                FixStep(order=i, action=a[:300], risk="medium")
                for i, a in enumerate(_split_steps(doc.sections.get("Resolution", "")), 1)
            ][:6]
            verification = (
                [doc.sections["Verification"][:300]] if "Verification" in doc.sections else []
            )
    log_refs = [t.ref_id for t in corr.timeline if origin and t.service == origin][:2]
    refs.extend(log_refs)

    where = origin.value if origin else "an unidentified service"
    if hit:
        summary = (
            f"Earliest failing dependency: {where}. Best matching known issue: "
            f"{hit.doc_id} ({hit.title})."
        )
    else:
        summary = (
            f"Earliest failing dependency: {where}. No knowledge-base document matches "
            "the observed errors; this may be a new problem."
        )
    reasoning = [
        f"{where} fails first in {corr.origin_share:.0%} of failing requests "
        f"({corr.pattern}) [{', '.join(log_refs) or 'no trace'}]",
        f"Best knowledge-base match: {hit.doc_id} [{hit.ref_id}]"
        if hit
        else "No relevant knowledge-base match; category left UNKNOWN",
        f"Produced without the LLM: {reason}",
    ]
    return RootCauseReport(
        root_cause_category=category,
        origin_service=origin,
        summary=summary[:600],
        reasoning_steps=reasoning,
        confidence=CONFIDENCE_CAP if hit else 0.2,
        evidence_refs=refs,
        recommended_fix=steps,
        verification_steps=verification,
        escalate_to=SERVICES[origin].owner_team if origin else None,
        deterministic=True,
    )


def _split_steps(text: str) -> list[str]:
    # A step marker ("2. ") starts the text or follows a sentence end, so "to 50. 2. Restart"
    # splits after "50", not inside it.
    parts = [
        p.strip(" .") for p in re.split(r"(?:^|(?<=[.;]))\s*\d{1,2}\.\s+", text) if p.strip(" .")
    ]
    if len(parts) <= 1:
        parts = [p.strip() for p in re.split(r"(?<=[.;])\s+", text) if p.strip()]
    return parts
