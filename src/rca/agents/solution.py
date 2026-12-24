"""Solution agent: one LLM call (medium thinking) that turns the evidence into a report.

The model fills a flat draft; this module maps it onto the domain report, keeps only known
categories and services, and applies the evidence-based confidence caps (DESIGN §7). If the call
is not affordable or fails, the deterministic report is returned instead.
"""

import re

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.fallback import build as fallback_report
from rca.agents.log_analysis import digest, incident_block, time_format
from rca.agents.prompts import load_prompt
from rca.schemas.evidence import REF_ID
from rca.schemas.findings import CorrelationReport, Hypothesis, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.llm import RootCauseDraftLLM
from rca.schemas.report import MAX_FIX_STEPS, FixStep, RootCauseReport
from rca.security.guards import untrusted
from rca.taxonomy import (
    SERVICES,
    UNLISTED,
    RootCauseCategory,
    active_services,
    parse_category,
    parse_service,
)

AGENT = "solution"
CAP_NO_KB = 0.5  # no knowledge-base document passed the relevance gate
CAP_CODE_UNKNOWN = 0.5  # the origin's main error code appears in no KB document
CAP_UNCLEAR_PATTERN = 0.6  # correlation could not single out one origin
CAP_UNKNOWN_CAUSE = 0.5  # the model named no cause, however sure it is of that
UNCLEAR_PATTERNS = ("multiple_independent", "unclear")  # the patterns that get that cap
_REFS = rf"{REF_ID}(?:,\s*{REF_ID})*"
# In brackets anywhere, or bare at the end: a bare one inside a sentence can be its object.
_CITATION = re.compile(rf"\s*(?:\[{_REFS}\]|\({_REFS}\)|\b{_REFS}(?=[.;]?\s*$))")


def run(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None = None,
    invalid_refs: list[str] | None = None,
    unsupported_claims: list[str] | None = None,
) -> RootCauseReport:
    """Produce the root-cause report. The last two arguments are feedback for a regeneration."""
    if findings.total_events == 0:  # nothing for the model to reason about
        return fallback_report(incident, findings, correlation, knowledge, ctx, "no log lines")
    if not ctx.can_call():
        return fallback_report(incident, findings, correlation, knowledge, ctx, "no LLM budget")
    prompt = load_prompt(AGENT)
    parts = prompt_parts(
        incident, findings, correlation, knowledge, change, invalid_refs, unsupported_claims
    )
    try:
        result = ctx.llm(
            AGENT,
            task=f"{AGENT}.report",
            system=prompt.system,
            user_parts=parts,
            schema=RootCauseDraftLLM,
            thinking="medium",
            prompt_version=prompt.version,
        )
    except FALLBACK_ERRORS as exc:
        ctx.notes.append(f"solution fell back: {type(exc).__name__}")
        reason = type(exc).__name__
        return fallback_report(incident, findings, correlation, knowledge, ctx, reason)
    citable_docs = {hit.ref_id for hit in knowledge.shown_hits}
    citable = set(citable_refs(findings, correlation, knowledge, change))
    report = to_report(result.data, correlation, citable_docs, citable)
    report.confidence = apply_caps(report.confidence, correlation, knowledge)
    if report.root_cause_category == RootCauseCategory.UNKNOWN:
        report.confidence = min(report.confidence, CAP_UNKNOWN_CAUSE)
    return report


def citable_refs(
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    change: ChangeReport | None,
) -> list[str]:
    """Every reference ID shown to the model in this run; nothing else may be cited."""
    refs = [hit.ref_id for hit in knowledge.shown_hits]
    refs += [entry.ref_id for entry in correlation.timeline]
    refs += [
        f"log:{log_id}" for cluster in findings.clusters for log_id in cluster.sample_log_ids[:3]
    ]
    if change:
        refs += [candidate.ref_id for candidate in change.candidates]
    return list(dict.fromkeys(refs))


# --------------------------------------------------------------------------- prompt
def prompt_parts(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    change: ChangeReport | None,
    invalid_refs: list[str] | None,
    unsupported_claims: list[str] | None = None,
) -> list[str]:
    """The user message, as separate parts: evidence first, task last."""
    parts = [
        incident_block(incident),
        untrusted("log_digest", digest(findings)),
        _correlation_block(correlation),
        _timeline_block(correlation, time_format(findings)),
    ]
    if findings.observations:
        parts.append(untrusted("observations", "\n".join(findings.observations)))
    if change and change.candidates:
        parts.append(_changes_block(change))
    for hit in knowledge.shown_hits:
        parts.append(untrusted("evidence", f'id="{hit.ref_id}" {hit.content}'))
    parts.extend(_knowledge_warnings(knowledge))

    logged = {cluster.service for cluster in findings.clusters}
    services = "; ".join(
        f"{service.value} (owner {SERVICES[service].owner_team})"
        for service in active_services()
        if service != UNLISTED or service in logged  # no answer for incidents of known systems
    )
    parts.append("Categories: " + ", ".join(category.value for category in RootCauseCategory))
    parts.append("Services: " + services)
    refs = citable_refs(findings, correlation, knowledge, change)
    parts.append("Citable references: " + ", ".join(refs))
    parts.extend(_regeneration_feedback(invalid_refs, unsupported_claims))
    parts.append("Task: produce the root-cause report. Use only the evidence above.")
    return parts


def _correlation_block(correlation: CorrelationReport) -> str:
    """Correlation's origin, share and pattern as a prompt section."""
    origin = correlation.origin_service.value if correlation.origin_service else "unknown"
    summary = f"origin: {origin}; {correlation.failure_share()}; pattern: {correlation.pattern}"
    hypotheses = "\n".join(f"- {hypothesis.statement}" for hypothesis in correlation.hypotheses)
    return f"<correlation>\n{summary}\n{hypotheses}\n</correlation>"


def _timeline_block(correlation: CorrelationReport, clock: str) -> str:
    """Each service's first failure, with its log reference, as a prompt section."""
    lines = [
        f"- {entry.ts:{clock}.%f}"[:-3] + f" {entry.service.value} {entry.signal} [{entry.ref_id}]"
        for entry in correlation.timeline
    ]
    return "<timeline>\n" + "\n".join(lines) + "\n</timeline>"


def _changes_block(change: ChangeReport) -> str:
    """The change analyser's candidates as a prompt section."""
    lines = [
        f"- [{candidate.ref_id}] {candidate.service.value} {candidate.change_type} "
        f"{candidate.minutes_before_first_error:.0f} min before first error; "
        f"{candidate.summary}; relevance {candidate.relevance}"
        for candidate in change.candidates
    ]
    return untrusted("changes", "\n".join(lines))


def _knowledge_warnings(knowledge: KnowledgeResult) -> list[str]:
    """Notes that tell the model the knowledge base did not cover this case."""
    warnings = []
    if not knowledge.relevant:
        warnings.append("Note: no knowledge-base document passed the relevance check.")
    if knowledge.origin_code and not knowledge.origin_code_known:
        warnings.append(
            f"Note: the origin's error code {knowledge.origin_code} appears in no "
            "knowledge-base document."
        )
    return warnings


def _regeneration_feedback(
    invalid_refs: list[str] | None, unsupported_claims: list[str] | None
) -> list[str]:
    """What was wrong with the previous report, for a regeneration.

    The model wrote the references and claims, so each list is an untrusted part of its own.
    """
    feedback = []
    if invalid_refs:
        feedback += [
            "Your previous report cited these references, which were not provided. "
            "Cite only the listed references.",
            untrusted("invalid_references", ", ".join(invalid_refs)),
        ]
    if unsupported_claims:
        feedback += [
            "A reviewer found these statements in your previous report unsupported by the "
            "evidence. Remove them or support them with the evidence shown.",
            untrusted("unsupported_claims", "- " + "\n- ".join(unsupported_claims)),
        ]
    return feedback


# --------------------------------------------------------------------------- answer
def to_report(
    draft: RootCauseDraftLLM,
    correlation: CorrelationReport,
    citable_docs: set[str] | None = None,
    citable: set[str] | None = None,
) -> RootCauseReport:
    """Map the flat draft onto the domain report, enforcing every bound in code.

    A fix step's source is kept only if it is one of the knowledge-base chunks shown to the
    model (`citable_docs`), and an alternative's supporting reference only if the model was
    shown it (`citable`); anything else is dropped rather than shown as a source.
    """
    origin = parse_service(draft.origin_service) or correlation.origin_service
    category = parse_category(draft.root_cause_category)
    reasoning = [step.strip()[:300] for step in draft.reasoning_steps if step.strip()][:6]
    alternatives = [
        Hypothesis(
            statement=alternative.statement[:300],
            category=parse_category(alternative.category),
            origin_service=parse_service(alternative.origin_service),
            # The verifier checks only the main answer's references, so these are checked here.
            supporting_refs=[
                ref.strip()
                for ref in alternative.supporting_refs
                if citable is not None and ref.strip() in citable
            ][:5],
            score=_clamp(alternative.score),
        )
        for alternative in draft.alternative_hypotheses[:2]
    ]
    # The model sometimes restates its own answer as an "alternative"; that adds nothing.
    alternatives = [
        alternative
        for alternative in alternatives
        if alternative.category != category or alternative.origin_service not in (origin, None)
    ]
    fix_steps = [
        FixStep(
            order=number,
            action=step.action.strip()[:300],
            risk=step.risk,
            where=step.where.strip()[:200] or None,
            how=step.how.strip()[:400] or None,
            check=step.check.strip()[:300] or None,
            source_ref=_known_source(step.source_ref, citable_docs),
        )
        for number, step in enumerate(draft.recommended_fix[:MAX_FIX_STEPS], start=1)
    ]
    # Engineers copy these into the fix status and learned fixes, where an ID means nothing.
    checks = [_CITATION.sub("", step).strip() for step in draft.verification_steps]
    verification = [check[:300] for check in checks if check.strip(".; ")]
    escalate_to = draft.escalate_to.strip() or (SERVICES[origin].owner_team if origin else "")
    return RootCauseReport(
        root_cause_category=category,
        origin_service=origin,
        summary=draft.summary.strip()[:600],
        reasoning_steps=reasoning or [draft.summary[:300]],
        confidence=_clamp(draft.confidence),
        evidence_refs=list(
            dict.fromkeys(ref.strip() for ref in draft.evidence_refs if ref.strip())
        ),
        alternative_hypotheses=alternatives,
        recommended_fix=fix_steps,
        verification_steps=verification[:5],
        escalate_to=escalate_to[:100] or None,
    )


def apply_caps(
    confidence: float, correlation: CorrelationReport, knowledge: KnowledgeResult
) -> float:
    """Final confidence = min(model confidence, every cap whose condition holds)."""
    caps = [confidence]
    if not knowledge.relevant:
        caps.append(CAP_NO_KB)
    if knowledge.origin_code and not knowledge.origin_code_known:
        caps.append(CAP_CODE_UNKNOWN)
    if correlation.pattern in UNCLEAR_PATTERNS:
        caps.append(CAP_UNCLEAR_PATTERN)
    return round(min(caps), 2)


def _known_source(ref: str, citable_docs: set[str] | None) -> str | None:
    """`ref` if it names a knowledge-base chunk the model was shown, else None."""
    ref = ref.strip()
    return ref if ref and citable_docs is not None and ref in citable_docs else None


def _clamp(value: float) -> float:
    """`value` limited to the range 0 to 1; NaN, which JSON from the model can hold, becomes 0."""
    return min(max(0.0, value), 1.0)  # in this order: max(nan, 0.0) would keep the NaN
