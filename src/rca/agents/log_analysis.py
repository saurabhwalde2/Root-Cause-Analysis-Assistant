"""Log Analysis agent: what do the logs in the window say?

Clustering is SQL (get_error_summary). With budget, the model may drill down with up to three
query_logs calls (one tool round) and then writes short observations. Without budget, or if the
model fails, the deterministic findings stand on their own.
"""

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.intake import widen
from rca.agents.prompts import load_prompt
from rca.schemas.findings import ErrorCluster, LatencyShift, LogFindings
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.schemas.llm import LogObservationsLLM
from rca.security.guards import QUARANTINE, is_suspicious, untrusted
from rca.taxonomy import ServiceId
from rca.tools.log_tools import ErrorSummary
from rca.tools.registry import run_tool_round

AGENT = "log_analysis"
MAX_CLUSTERS = 15
LATENCY_SHIFT_FACTOR = 2.0


def run(inp: IncidentInput, ctx: AgentContext) -> LogFindings:
    window = inp.window
    summary = _summary(window, ctx)
    widened = False
    if summary.total_events == 0:
        window, widened = widen(window, ctx.settings), True
        summary = _summary(window, ctx)
        ctx.notes.append("no logs in the window; widened once")
    findings = _deterministic(summary, window)
    if widened:
        findings.observations = ["The original window held no logs; it was widened once."]
    if findings.total_events == 0 or not ctx.can_call():
        return findings
    try:
        return _with_llm(inp, findings, ctx)
    except FALLBACK_ERRORS as exc:
        ctx.notes.append(f"log_analysis LLM step skipped: {type(exc).__name__}")
        return findings


def _summary(w: TimeWindow, ctx: AgentContext) -> ErrorSummary:
    return ctx.tools.call(AGENT, "get_error_summary", {"start": w.start, "end": w.end}, ctx.step_id)


def _deterministic(summary: ErrorSummary, w: TimeWindow) -> LogFindings:
    injection_flags = 0
    clusters: list[ErrorCluster] = []
    rows = sorted(
        (c for c in summary.clusters if not c.benign and c.service in ServiceId._value2member_map_),
        key=lambda c: (c.first_seen, -c.count),
    )
    for c in rows:
        message = c.sample_message
        if is_suspicious(message):
            injection_flags += c.count
            message = QUARANTINE
            if c.error_code is None:
                continue  # an injection-only cluster carries no diagnostic signal
        if len(clusters) < MAX_CLUSTERS:
            clusters.append(
                ErrorCluster(
                    service=ServiceId(c.service),
                    error_code=c.error_code,
                    count=c.count,
                    first_seen=c.first_seen,
                    last_seen=c.last_seen,
                    sample_log_ids=c.sample_log_ids[:5],
                    sample_message=message,
                )
            )
    shifts = [
        LatencyShift(
            service=ServiceId(r.service),
            baseline_p95_ms=r.baseline_p95_ms,
            window_p95_ms=r.window_p95_ms,
        )
        for r in summary.latency
        if r.baseline_p95_ms > 0 and r.window_p95_ms >= LATENCY_SHIFT_FACTOR * r.baseline_p95_ms
    ]
    suspected: list[ServiceId] = []
    for svc in (c.service for c in clusters):
        if svc not in suspected:
            suspected.append(svc)
    for s in shifts:
        if s.service not in suspected:
            suspected.append(s.service)
    return LogFindings(
        window_start=w.start,
        window_end=w.end,
        total_events=summary.total_events,
        error_events=summary.error_events,
        clusters=clusters,
        latency_shifts=shifts,
        suspected_services=suspected,
        injection_flags=injection_flags,
    )


def digest(f: LogFindings) -> str:
    """Bounded text view of the findings for prompts (clusters + latency shifts)."""
    lines = [
        f"window {f.window_start:%Y-%m-%d %H:%M:%S}Z to {f.window_end:%H:%M:%S}Z, "
        f"{f.total_events} lines, {f.error_events} errors"
    ]
    for c in f.clusters:
        refs = ", ".join(f"log:{i}" for i in c.sample_log_ids[:3])
        lines.append(
            f"- {c.service.value} {c.error_code or '(no code)'} x{c.count} "
            f"first {c.first_seen:%H:%M:%S} last {c.last_seen:%H:%M:%S} [{refs}] "
            f'"{c.sample_message[:160]}"'
        )
    for s in f.latency_shifts:
        lines.append(
            f"- latency {s.service.value}: p95 {s.baseline_p95_ms} ms -> {s.window_p95_ms} ms"
        )
    return "\n".join(lines)


def _with_llm(inp: IncidentInput, findings: LogFindings, ctx: AgentContext) -> LogFindings:
    prompt = load_prompt(AGENT)
    incident = (
        f"<incident>{inp.incident_id} [{inp.severity.value}] {inp.title}\n{inp.symptom}"
        f"\nreported {inp.reported_at:%Y-%m-%d %H:%M}Z</incident>"
    )
    parts = [incident, untrusted("log_digest", digest(findings))]
    # Optional drill-down round (real tool calling), only if the summary call stays affordable.
    if ctx.can_call(2):
        outcomes, _ = run_tool_round(
            _CountingGateway(ctx),
            ctx.tools,
            AGENT,
            system=prompt.system,
            user_parts=[*parts, "Request query_logs calls if they would help; otherwise none."],
            step_id=ctx.step_id,
            run_id=ctx.run_id,
            tools=("query_logs",),
        )
        for o in outcomes:
            parts.append(untrusted("tool_result", f"{o.name}: {o.as_prompt_text(2500)}"))
    parts.append("Task: return observations, suspected_services and requested_specialists.")
    result = ctx.llm(
        AGENT,
        task=f"{AGENT}.summary",
        system=prompt.system,
        user_parts=parts,
        schema=LogObservationsLLM,
        thinking="low",
        prompt_version=prompt.version,
    )
    data: LogObservationsLLM = result.data
    known = ServiceId._value2member_map_
    suspected = [ServiceId(s) for s in data.suspected_services if s in known]
    findings.observations = [o.strip()[:300] for o in data.observations if o.strip()][:5]
    findings.suspected_services = list(dict.fromkeys(suspected + findings.suspected_services))
    findings.requested_specialists = list(dict.fromkeys(data.requested_specialists))
    return findings


class _CountingGateway:
    """Routes the tool round through ctx.llm so its call counts against the agent allowance."""

    def __init__(self, ctx: AgentContext) -> None:
        self._ctx = ctx

    def generate_structured(self, **kwargs):
        kwargs.pop("run_id", None)
        kwargs.pop("agent", None)
        return self._ctx.llm(AGENT, prompt_version=load_prompt(AGENT).version, **kwargs)
