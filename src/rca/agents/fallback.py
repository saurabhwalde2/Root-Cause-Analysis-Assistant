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
from rca.schemas.report import MAX_FIX_STEPS, FixStep, RootCauseReport
from rca.taxonomy import SERVICES, UNLISTED, RootCauseCategory, blamed_dependency
from rca.tools.kb_tools import KbDocView

AGENT = "fallback"
CONFIDENCE_CAP = 0.4
NO_MATCH_CONFIDENCE = 0.2


def best_hit(knowledge: KnowledgeResult) -> KbHit | None:
    """The top relevant hit that names a category, preferring an exact error-code match.

    A document written by an engineer counts without one: no category may fit its problem.
    """
    if not knowledge.relevant:
        return None
    if knowledge.origin_code and not knowledge.origin_code_known:
        return None  # the error the failure starts with is not documented anywhere
    candidates = [hit for hit in knowledge.hits if hit.category or hit.doc_type == "learned"]
    if not candidates:
        return None
    matched = [hit for hit in candidates if hit.code_match]
    return (matched or candidates)[0]


def _origin_log_refs(correlation: CorrelationReport) -> list[str]:
    """Up to two timeline lines for the origin.

    An origin that logs nothing (the external payment provider) is cited through the lines
    that blame it, so the report still shows the engineer real log evidence.
    """
    origin = correlation.origin_service
    if origin is None:
        return []
    own = [entry.ref_id for entry in correlation.timeline if entry.service == origin]
    blaming = [
        entry.ref_id for entry in correlation.timeline if blamed_dependency(entry.signal) == origin
    ]
    return (own or blaming)[:2]


def build(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    reason: str = "LLM not used",
) -> RootCauseReport:
    """The deterministic report: category from the best KB match, origin from correlation."""
    if findings.total_events == 0:
        return insufficient_data(incident, findings, reason)
    hit = best_hit(knowledge)
    origin = correlation.origin_service
    fix_steps, verification = _resolution_from_doc(hit, ctx) if hit else ([], [])
    log_refs = _origin_log_refs(correlation)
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
        f"{where}: {correlation.failure_share()} "
        f"({correlation.pattern}) [{', '.join(log_refs) or 'no trace'}]",
        knowledge_step,
        f"Produced without the LLM: {reason}",
    ]
    return RootCauseReport(
        root_cause_category=RootCauseCategory((hit and hit.category) or "UNKNOWN"),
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
    The fix steps are fixed first checks that hold for any incident without logs; nothing here
    is guessed about the cause.
    """
    window = f"{findings.window_start:%Y-%m-%d %H:%M} to {findings.window_end:%Y-%m-%d %H:%M} UTC"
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
        recommended_fix=first_checks(incident, window),
        verification_steps=[
            "Log lines from the affected services are visible for the reported time.",
            "A new analysis of the incident reads log lines and names where the failure started.",
        ],
        escalate_to=SERVICES[affected].owner_team if affected else None,
        deterministic=True,
    )


def first_checks(incident: IncidentInput, window: str) -> list[FixStep]:
    """Standard first checks for an incident with no logs to analyse; none names a cause."""
    services = ", ".join(
        "the system named in the ticket" if service == UNLISTED else service.value
        for service in incident.affected_services
    )
    services = services or "the services the users rely on"
    return [
        FixStep(
            order=1,
            action="Check that the affected services are sending their logs.",
            risk="low",
            where=services,
            how=(
                "Look for any recent log lines from these services in the log store. If there "
                "are none, check the log shipping agent on their hosts."
            ),
            check="New log lines from each service appear in the log store.",
        ),
        FixStep(
            order=2,
            action="Confirm the reported time, including the time zone.",
            risk="low",
            where="The incident ticket",
            how=(
                f"Ask when users first saw the problem. The logs searched were {window}. If the "
                "time was wrong, report the incident again with the right time."
            ),
            check="The corrected time falls in a period that has log lines.",
        ),
        FixStep(
            order=3,
            action="Look at the health dashboards and alerts for the affected services.",
            risk="low",
            where=services,
            how="Note error rates, slow responses and any alert that fired around the reported "
            "time.",
            check="You know whether the services are failing now, and since when.",
        ),
        FixStep(
            order=4,
            action="Ask the owning teams about recent deployments or configuration changes.",
            risk="low",
            where=services,
            how="Check the deployment and change history for the hours before the report.",
            check="Any change made shortly before the problem is known and recorded.",
        ),
    ]


def _resolution_from_doc(hit: KbHit, ctx: AgentContext) -> tuple[list[FixStep], list[str]]:
    """Fix steps from the document's Resolution section, and its Verification text.

    A failed lookup gives no steps and a note: this path is the run's last resort, so a
    database error here must not fail the run.
    """
    outcome = ctx.tools.try_call(AGENT, "get_kb_doc", {"doc_id": hit.doc_id}, ctx.step_id)
    if not outcome.ok:
        ctx.notes.append(f"resolution lookup failed: {outcome.error}")
        return [], []
    doc: KbDocView | None = outcome.result
    if doc is None:
        return [], []
    chunk_id = doc.section_chunks.get("Resolution")
    source_ref = f"kb:{chunk_id}" if chunk_id else hit.ref_id
    fix_steps = [
        FixStep(
            order=number,
            action=step["action"][:300],
            risk="medium",
            where=step.get("where", "")[:200] or None,
            how=step.get("how", "")[:400] or None,
            check=step.get("check", "")[:300] or None,
            source_ref=source_ref,
        )
        for number, step in enumerate(_parse_steps(doc.sections.get("Resolution", "")), start=1)
    ][:MAX_FIX_STEPS]
    verification = [doc.sections["Verification"][:300]] if "Verification" in doc.sections else []
    return fix_steps, verification


_STEP_LABEL = re.compile(r"\s*\b(Where|How|Check):\s*")
_FIRST_STEP = re.compile(r"\s*1\.\s+")  # a numbered list starts with "1. "


def _parse_steps(text: str) -> list[dict[str, str]]:
    """Resolution text as steps: "action", plus "where", "how" and "check" when labelled.

    Knowledge-base steps read "1. Do this. Where: ... How: ... Check: ..." (see
    data_gen/kb_resolutions.py); older one-line resolutions give the action alone.
    """
    steps = []
    for step in _split_steps(text):
        action, *labelled = _STEP_LABEL.split(step)
        fields = {
            label.lower(): value.strip(" .;")
            for label, value in zip(labelled[::2], labelled[1::2], strict=False)
        }
        steps.append({"action": action.strip(" .;"), **fields})
    return steps


def _split_steps(text: str) -> list[str]:
    """Split a Resolution section into steps, each a capitalised sentence without end punctuation.

    A step marker ("2. ") starts the text or follows a sentence end, so "to 50. 2. Restart"
    splits after "50", not inside it. A list with a single step ("1. Restart ... Where: ...")
    stays one step. Text without numbered steps is split into sentences.
    """
    numbered = re.split(r"(?:^|(?<=[.;]))\s*\d{1,2}\.\s+", text)
    steps = [step.strip(" .;") for step in numbered if step.strip(" .;")]
    if len(steps) <= 1 and not _FIRST_STEP.match(text):
        sentences = re.split(r"(?<=[.;])\s+", text)
        steps = [sentence.strip(" .;") for sentence in sentences if sentence.strip(" .;")]
    return [step[:1].upper() + step[1:] for step in steps]  # "open a ticket" -> "Open a ticket"
