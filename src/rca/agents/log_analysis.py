"""Log Analysis agent: what do the logs in the incident window say?

The clustering itself is SQL (get_error_summary). If the budget allows, the model may first
look closer with up to three query_logs calls (one tool round), then writes a few short
observations. Without budget, or if the model fails, the deterministic findings stand alone.
"""

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.intake import widen
from rca.agents.prompts import load_prompt
from rca.agents.tool_round import run_tool_round
from rca.schemas.findings import ErrorCluster, LatencyShift, LogFindings
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.schemas.llm import LogObservationsLLM
from rca.security.guards import QUARANTINE, is_suspicious, untrusted
from rca.taxonomy import ServiceId, parse_service
from rca.tools.log_tools import ClusterRow, ErrorSummary

AGENT = "log_analysis"
MAX_CLUSTERS = 15
LATENCY_SHIFT_FACTOR = 2.0  # window p95 at least this many times the baseline p95


def run(incident: IncidentInput, ctx: AgentContext) -> LogFindings:
    """Summarise the incident window's logs; widen the window once if it is empty."""
    window = incident.window
    summary = _error_summary(window, ctx)
    widened = False
    if summary.total_events == 0:
        window, widened = widen(window, ctx.settings), True
        summary = _error_summary(window, ctx)
        ctx.notes.append("no logs in the window; widened once")

    findings = _deterministic_findings(summary, window)
    if widened:
        findings.observations = ["The original window held no logs; it was widened once."]
    if findings.total_events == 0 or not ctx.can_call():
        return findings
    try:
        return _add_llm_observations(incident, findings, ctx)
    except FALLBACK_ERRORS as exc:
        ctx.notes.append(f"log_analysis LLM step skipped: {type(exc).__name__}")
        return findings


def _error_summary(window: TimeWindow, ctx: AgentContext) -> ErrorSummary:
    """Error clusters and latency for `window`, from the read-only log tool."""
    args = {"start": window.start, "end": window.end}
    return ctx.tools.call(AGENT, "get_error_summary", args, ctx.step_id)


def _deterministic_findings(summary: ErrorSummary, window: TimeWindow) -> LogFindings:
    """Clusters without benign noise, injection lines quarantined, suspects by first failure."""
    clusters, injection_flags = _clean_clusters(summary.clusters)
    latency_shifts = [
        LatencyShift(
            service=ServiceId(row.service),
            baseline_p95_ms=row.baseline_p95_ms,
            window_p95_ms=row.window_p95_ms,
        )
        for row in summary.latency
        if parse_service(row.service) is not None  # as for clusters: ServiceId() would raise
        and row.baseline_p95_ms > 0
        and row.window_p95_ms >= LATENCY_SHIFT_FACTOR * row.baseline_p95_ms
    ]
    suspects = [cluster.service for cluster in clusters] + [
        shift.service for shift in latency_shifts
    ]
    return LogFindings(
        window_start=window.start,
        window_end=window.end,
        total_events=summary.total_events,
        error_events=summary.error_events,
        clusters=clusters,
        latency_shifts=latency_shifts,
        suspected_services=list(dict.fromkeys(suspects)),
        injection_flags=injection_flags,
        truncated=summary.truncated,
    )


def _clean_clusters(rows: list[ClusterRow]) -> tuple[list[ErrorCluster], int]:
    """Drop benign clusters, quarantine instruction-like samples; return (clusters, flags)."""
    relevant = [row for row in rows if not row.benign and parse_service(row.service) is not None]
    relevant.sort(key=lambda row: (row.first_seen, -row.count))
    clusters: list[ErrorCluster] = []
    injection_flags = 0
    for row in relevant:
        message = row.sample_message
        if is_suspicious(message):
            injection_flags += row.count
            message = QUARANTINE
            if row.error_code is None:
                continue  # an injection-only cluster carries no diagnostic signal
        if len(clusters) < MAX_CLUSTERS:
            clusters.append(
                ErrorCluster(
                    service=ServiceId(row.service),
                    error_code=row.error_code,
                    count=row.count,
                    first_seen=row.first_seen,
                    last_seen=row.last_seen,
                    sample_log_ids=row.sample_log_ids[:5],
                    sample_message=message,
                )
            )
    return clusters, injection_flags


def digest(findings: LogFindings) -> str:
    """Bounded text view of the findings for prompts (clusters and latency shifts)."""
    lines = [
        f"window {findings.window_start:%Y-%m-%d %H:%M:%S}Z to {findings.window_end:%H:%M:%S}Z, "
        f"{findings.total_events} lines, {findings.error_events} errors"
    ]
    for cluster in findings.clusters:
        refs = ", ".join(f"log:{log_id}" for log_id in cluster.sample_log_ids[:3])
        lines.append(
            f"- {cluster.service.value} {cluster.error_code or '(no code)'} x{cluster.count} "
            f"first {cluster.first_seen:%H:%M:%S} last {cluster.last_seen:%H:%M:%S} [{refs}] "
            f'"{cluster.sample_message[:160]}"'
        )
    for shift in findings.latency_shifts:
        lines.append(
            f"- latency {shift.service.value}: p95 {shift.baseline_p95_ms} ms -> "
            f"{shift.window_p95_ms} ms"
        )
    return "\n".join(lines)


def incident_block(incident: IncidentInput) -> str:
    """The incident as a prompt section (ticket text is already masked)."""
    return (
        f"<incident>{incident.incident_id} [{incident.severity.value}] {incident.title}\n"
        f"{incident.symptom}\nreported {incident.reported_at:%Y-%m-%d %H:%M}Z</incident>"
    )


def _add_llm_observations(
    incident: IncidentInput, findings: LogFindings, ctx: AgentContext
) -> LogFindings:
    """Let the model drill into the logs and add short observations."""
    prompt = load_prompt(AGENT)
    parts = [incident_block(incident), untrusted("log_digest", digest(findings))]

    # Optional drill-down (real tool calling), only if the summary call is still affordable after.
    if ctx.can_call(2):
        outcomes = run_tool_round(
            ctx,
            AGENT,
            system=prompt.system,
            user_parts=[*parts, "Request query_logs calls if they would help; otherwise none."],
            prompt_version=prompt.version,
            tools=("query_logs",),
        )
        for outcome in outcomes:
            parts.append(
                untrusted("tool_result", f"{outcome.name}: {outcome.as_prompt_text(2500)}")
            )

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
    answer: LogObservationsLLM = result.data
    model_suspects = [
        service
        for service in (parse_service(name) for name in answer.suspected_services)
        if service is not None
    ]
    observations = [text.strip()[:300] for text in answer.observations if text.strip()]
    findings.observations = observations[:5]
    findings.suspected_services = list(dict.fromkeys(model_suspects + findings.suspected_services))
    findings.requested_specialists = list(dict.fromkeys(answer.requested_specialists))
    return findings
