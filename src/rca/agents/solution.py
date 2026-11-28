"""Solution agent: one LLM call (medium thinking) that turns the evidence into a report.

The model fills a flat draft; the agent maps it onto the domain report, keeps only known
categories and services, and applies the evidence-based confidence caps (DESIGN §7). If the
call is not affordable or fails, the deterministic report is returned instead.
"""

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.fallback import build as fallback_report
from rca.agents.log_analysis import digest
from rca.agents.prompts import load_prompt
from rca.schemas.findings import CorrelationReport, Hypothesis, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.llm import RootCauseDraftLLM
from rca.schemas.report import FixStep, RootCauseReport
from rca.security.guards import untrusted
from rca.taxonomy import SERVICES, RootCauseCategory, ServiceId

AGENT = "solution"
CAP_NO_KB = 0.5
CAP_CODE_UNKNOWN = 0.5
CAP_UNCLEAR_PATTERN = 0.6


def run(
    inp: IncidentInput,
    findings: LogFindings,
    corr: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None = None,
    invalid_refs: list[str] | None = None,
    unsupported_claims: list[str] | None = None,
) -> RootCauseReport:
    if not ctx.can_call():
        return fallback_report(inp, findings, corr, knowledge, ctx, "no LLM budget")
    prompt = load_prompt(AGENT)
    try:
        result = ctx.llm(
            AGENT,
            task=f"{AGENT}.report",
            system=prompt.system,
            user_parts=user_parts(
                inp, findings, corr, knowledge, change, invalid_refs, unsupported_claims
            ),
            schema=RootCauseDraftLLM,
            thinking="medium",
            prompt_version=prompt.version,
        )
    except FALLBACK_ERRORS as exc:
        ctx.notes.append(f"solution fell back: {type(exc).__name__}")
        return fallback_report(inp, findings, corr, knowledge, ctx, type(exc).__name__)
    report = to_report(result.data, corr)
    report.confidence = apply_caps(report.confidence, corr, knowledge)
    return report


def citable_refs(
    findings: LogFindings,
    corr: CorrelationReport,
    knowledge: KnowledgeResult,
    change: ChangeReport | None,
) -> list[str]:
    refs = [h.ref_id for h in knowledge.hits]
    refs += [t.ref_id for t in corr.timeline]
    refs += [f"log:{i}" for c in findings.clusters for i in c.sample_log_ids[:3]]
    if change:
        refs += [c.ref_id for c in change.candidates]
    return list(dict.fromkeys(refs))


def user_parts(
    inp: IncidentInput,
    findings: LogFindings,
    corr: CorrelationReport,
    knowledge: KnowledgeResult,
    change: ChangeReport | None,
    invalid_refs: list[str] | None,
    unsupported_claims: list[str] | None = None,
) -> list[str]:
    timeline = "\n".join(
        f"- {t.ts:%H:%M:%S.%f}"[:-3] + f" {t.service.value} {t.signal} [{t.ref_id}]"
        for t in corr.timeline
    )
    correlation = (
        f"origin: {corr.origin_service.value if corr.origin_service else 'unknown'}; "
        f"fails first in {corr.origin_share:.0%} of {corr.traces_examined} failing requests; "
        f"pattern: {corr.pattern}\n" + "\n".join(f"- {h.statement}" for h in corr.hypotheses)
    )
    parts = [
        f"<incident>{inp.incident_id} [{inp.severity.value}] {inp.title}\n{inp.symptom}\n"
        f"reported {inp.reported_at:%Y-%m-%d %H:%M}Z</incident>",
        untrusted("log_digest", digest(findings)),
        "<correlation>\n" + correlation + "\n</correlation>",
        "<timeline>\n" + timeline + "\n</timeline>",
    ]
    if findings.observations:
        parts.append("<observations>\n" + "\n".join(findings.observations) + "\n</observations>")
    if change and change.candidates:
        parts.append(
            "<changes>\n"
            + "\n".join(
                f"- [{c.ref_id}] {c.service.value} {c.change_type} "
                f"{c.minutes_before_first_error:.0f} min before first error; {c.summary}; "
                f"relevance {c.relevance}"
                for c in change.candidates
            )
            + "\n</changes>"
        )
    for h in knowledge.hits:
        parts.append(untrusted("evidence", f'id="{h.ref_id}" {h.content}'))
    if not knowledge.relevant:
        parts.append("Note: no knowledge-base document passed the relevance check.")
    if knowledge.origin_code and not knowledge.origin_code_known:
        parts.append(
            f"Note: the origin's error code {knowledge.origin_code} appears in no "
            "knowledge-base document."
        )
    services = "; ".join(f"{s.value} (owner {i.owner_team})" for s, i in SERVICES.items())
    parts.append("Categories: " + ", ".join(c.value for c in RootCauseCategory))
    parts.append("Services: " + services)
    parts.append(
        "Citable references: " + ", ".join(citable_refs(findings, corr, knowledge, change))
    )
    if invalid_refs:
        parts.append(
            "Your previous report cited references that were not provided: "
            + ", ".join(invalid_refs)
            + ". Cite only the listed references."
        )
    if unsupported_claims:
        parts.append(
            "A reviewer found these statements in your previous report unsupported by the "
            "evidence. Remove them or support them with the evidence shown:\n- "
            + "\n- ".join(unsupported_claims)
        )
    parts.append("Task: produce the root-cause report. Use only the evidence above.")
    return parts


def _category(value: str) -> RootCauseCategory:
    v = value.strip().upper()
    return (
        RootCauseCategory(v)
        if v in RootCauseCategory._value2member_map_
        else (RootCauseCategory.UNKNOWN)
    )


def _service(value: str, default: ServiceId | None) -> ServiceId | None:
    v = value.strip().lower()
    return ServiceId(v) if v in ServiceId._value2member_map_ else default


def to_report(d: RootCauseDraftLLM, corr: CorrelationReport) -> RootCauseReport:
    """Map the flat draft onto the domain report, enforcing bounds in code."""
    origin = _service(d.origin_service, corr.origin_service)
    steps = [s.strip()[:300] for s in d.reasoning_steps if s.strip()][:6] or [d.summary[:300]]
    alts = [
        Hypothesis(
            statement=a.statement[:300],
            category=_category(a.category),
            origin_service=_service(a.origin_service, None),
            supporting_refs=a.supporting_refs[:5],
            score=min(max(a.score, 0.0), 1.0),
        )
        for a in d.alternative_hypotheses[:2]
    ]
    escalate = d.escalate_to.strip() or (SERVICES[origin].owner_team if origin else "")
    return RootCauseReport(
        root_cause_category=_category(d.root_cause_category),
        origin_service=origin,
        summary=d.summary.strip()[:600],
        reasoning_steps=steps,
        confidence=min(max(d.confidence, 0.0), 1.0),
        evidence_refs=list(dict.fromkeys(r.strip() for r in d.evidence_refs if r.strip())),
        alternative_hypotheses=alts,
        recommended_fix=[
            FixStep(order=i, action=f.action.strip()[:300], risk=f.risk)
            for i, f in enumerate(d.recommended_fix[:6], 1)
        ],
        verification_steps=[v.strip()[:300] for v in d.verification_steps if v.strip()][:5],
        escalate_to=escalate[:100] or None,
    )


def apply_caps(confidence: float, corr: CorrelationReport, knowledge: KnowledgeResult) -> float:
    """Final confidence = min(model confidence, every cap whose condition holds)."""
    caps = [confidence]
    if not knowledge.relevant:
        caps.append(CAP_NO_KB)
    if knowledge.origin_code and not knowledge.origin_code_known:
        caps.append(CAP_CODE_UNKNOWN)
    if corr.pattern in ("multiple_independent", "unclear"):
        caps.append(CAP_UNCLEAR_PATTERN)
    return round(min(caps), 2)
