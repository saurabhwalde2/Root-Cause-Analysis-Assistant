"""Log Analysis agent: what do the logs in the incident window say?

A window that opens on errors already under way is extended back until it opens quietly, so a
late-reported fault is still read from its onset. Lines a person added to the incident are read
whatever their time.

The clustering itself is SQL (get_error_summary). If the budget allows, the model may first
look closer with up to three query_logs calls (one tool round), then writes a few short
observations. Without budget, or if the model fails, the deterministic findings stand alone.
"""

import time
from datetime import timedelta
from typing import Any

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.intake import widen
from rca.agents.prompts import load_prompt
from rca.agents.tool_round import run_tool_round
from rca.errors import ToolError
from rca.schemas.findings import ErrorCluster, LatencyShift, LogFindings
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.schemas.llm import LogObservationsLLM
from rca.schemas.tools import MAX_WINDOW_HOURS
from rca.security.guards import QUARANTINE, is_suspicious, untrusted
from rca.taxonomy import ServiceId, parse_service
from rca.tools.log_tools import ClusterRow, ErrorSummary, MessageRow

AGENT = "log_analysis"
MAX_CLUSTERS = 15
MAX_QUARANTINED = 20  # hidden lines listed for people; the count covers them all
LATENCY_SHIFT_FACTOR = 2.0  # window p95 at least this many times the baseline p95
# A fault is under way at the window's start if one error code repeats this often in its first
# minutes. shortcut: a fault with no error code (only slow) is missed, add latency if one matters.
EDGE_SPAN = timedelta(minutes=10)
EDGE_MIN_LINES = 3
LOOK_BACK_SHARE = 0.5  # of the run's time; the rest is for the diagnosis


def run(incident: IncidentInput, ctx: AgentContext) -> LogFindings:
    """Summarise the incident window's logs; widen it if empty, or look back if cut short."""
    window = incident.window
    summary = _error_summary(window, ctx)
    widened = False
    if summary.total_events == 0:
        window, widened = widen(window, ctx.settings), True
        summary = _error_summary(window, ctx)
        ctx.notes.append("no logs in the window; widened once")

    window, summary, started_earlier = _look_back(window, summary, ctx)
    findings = _deterministic_findings(summary, window)
    findings.started_earlier = started_earlier
    if widened:
        findings.observations = ["The original window held no logs; it was widened once."]
    if findings.total_events == 0 or not ctx.can_call():
        return findings
    try:
        return _add_llm_observations(incident, findings, ctx)
    except FALLBACK_ERRORS as exc:
        ctx.notes.append(f"log_analysis LLM step skipped: {type(exc).__name__}")
        return findings


def _error_summary(
    window: TimeWindow, ctx: AgentContext, window_only: bool = False
) -> ErrorSummary:
    """Error clusters and latency for `window`, from the read-only log tool.

    Lines added to the incident count whatever their time, unless `window_only`.
    """
    args: dict[str, Any] = {"start": window.start, "end": window.end}
    if window_only:
        args["window_only"] = True
    return ctx.tools.call(AGENT, "get_error_summary", args, ctx.step_id)


def _look_back(
    window: TimeWindow, summary: ErrorSummary, ctx: AgentContext
) -> tuple[TimeWindow, ErrorSummary, bool]:
    """Move the window's start back, a step at a time, until no fault is under way there.

    Returns (window, its summary, whether a fault is still under way at the earliest start).
    If a longer window cannot be read, in a busy system mostly for lack of time, or half the
    run's time is gone, the last one read is kept and reported as having started earlier, so a
    person reviews it.
    """
    hours = min(ctx.settings.window_max_hours, MAX_WINDOW_HOURS)
    earliest = window.end - timedelta(hours=hours)
    step = timedelta(minutes=ctx.settings.window_widen_min)
    try:
        while _under_way_at_start(window, summary, ctx):
            start = max(earliest, window.start - step)
            if start >= window.start:
                return window, summary, True
            reserve_s = ctx.settings.run_deadline_s * (1 - LOOK_BACK_SHARE)
            if ctx.deadline is not None and ctx.deadline - time.time() < reserve_s:
                raise ToolError("half of the run's time is used")
            longer = TimeWindow(start=start, end=window.end)
            summary = _error_summary(longer, ctx)
            window = longer
            ctx.notes.append(f"errors at the window start; looked back to {start:%Y-%m-%d %H:%M}Z")
    except ToolError as exc:
        ctx.notes.append(f"look-back stopped at {window.start:%Y-%m-%d %H:%M}Z: {exc}")
        return window, summary, True
    return window, summary, False


def _under_way_at_start(window: TimeWindow, summary: ErrorSummary, ctx: AgentContext) -> bool:
    """Whether a non-benign error code repeats in the window's first minutes."""
    edge = TimeWindow(start=window.start, end=window.start + EDGE_SPAN)
    if not any(_is_failure(row) and row.first_seen <= edge.end for row in summary.clusters):
        return False  # the usual case, answered without another query
    return any(
        _is_failure(row) and row.count >= EDGE_MIN_LINES
        for row in _error_summary(edge, ctx, window_only=True).clusters
    )


def _is_failure(row: ClusterRow) -> bool:
    """Whether a cluster carries a non-benign error code."""
    return row.error_code is not None and not row.benign


def _deterministic_findings(summary: ErrorSummary, window: TimeWindow) -> LogFindings:
    """Clusters without benign noise, injection lines quarantined, suspects by first failure."""
    clusters, injection_flags, quarantined = _clean_clusters(summary.clusters)
    kept = _earliest_and_loudest(clusters)
    more_flags, more_ids = _unsampled_injections(summary.messages, quarantined)
    injection_flags += more_flags
    quarantined = (quarantined + more_ids)[:MAX_QUARANTINED]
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
    suspects = [cluster.service for cluster in kept] + [shift.service for shift in latency_shifts]
    return LogFindings(
        window_start=window.start,
        window_end=window.end,
        total_events=summary.total_events,
        error_events=summary.error_events,
        clusters=kept,
        latency_shifts=latency_shifts,
        suspected_services=list(dict.fromkeys(suspects)),
        injection_flags=injection_flags,
        quarantined_log_ids=quarantined,
        truncated=summary.truncated or len(kept) < len(clusters),
    )


def _clean_clusters(rows: list[ClusterRow]) -> tuple[list[ErrorCluster], int, list[int]]:
    """Drop benign clusters, quarantine instruction-like samples.

    Returns (clusters, flagged line count, IDs of the quarantined sample lines).
    """
    relevant = [row for row in rows if not row.benign and parse_service(row.service) is not None]
    relevant.sort(key=lambda row: (row.first_seen, -row.count))
    clusters: list[ErrorCluster] = []
    injection_flags = 0
    quarantined: list[int] = []
    for row in relevant:
        message = row.sample_message
        if is_suspicious(message):
            injection_flags += row.count
            # The sample message is the cluster's earliest line, which is its first sample ID.
            quarantined += row.sample_log_ids[:1]
            message = QUARANTINE
            if row.error_code is None:
                continue  # an injection-only cluster carries no diagnostic signal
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
    return clusters, injection_flags, quarantined


def _earliest_and_loudest(clusters: list[ErrorCluster]) -> list[ErrorCluster]:
    """At most MAX_CLUSTERS of `clusters` (oldest first), in the same order.

    The first to fail points at the origin, but a fault that starts late can be the loudest, so
    a cluster is kept for its place in either order. The log tool's own cap works the same way.
    """
    by_count = sorted(range(len(clusters)), key=lambda index: -clusters[index].count)
    place = {index: min(index, loudness) for loudness, index in enumerate(by_count)}
    kept = sorted(place, key=lambda index: (place[index], index))[:MAX_CLUSTERS]
    return [clusters[index] for index in sorted(kept)]


def _unsampled_injections(messages: list[MessageRow], already: list[int]) -> tuple[int, list[int]]:
    """Instruction-like lines not yet flagged: (line count, each message's first line ID).

    `_clean_clusters` checks only each cluster's sample (`already` holds what it flagged); this
    finds the rest, e.g. a planted line among many ordinary code-less warnings of one service.
    """
    flags, log_ids = 0, []
    for row in messages:
        if row.log_id not in already and is_suspicious(row.message):
            flags += row.count
            log_ids.append(row.log_id)
    return flags, log_ids


def time_format(findings: LogFindings) -> str:
    """How prompts write a log time: with its date only if the lines cover more than one day."""
    days = {findings.window_start.date(), findings.window_end.date()}
    for cluster in findings.clusters:
        days |= {cluster.first_seen.date(), cluster.last_seen.date()}
    return "%H:%M:%S" if len(days) == 1 else "%Y-%m-%d %H:%M:%S"


def digest(findings: LogFindings) -> str:
    """Bounded text view of the findings for prompts (clusters and latency shifts)."""
    clock = time_format(findings)
    lines = [
        f"window {findings.window_start:%Y-%m-%d %H:%M:%S}Z to {findings.window_end:{clock}}Z, "
        f"{findings.total_events} lines, {findings.error_events} errors"
    ]
    if findings.outside_window():
        lines[0] += "; lines an engineer added to the incident are counted whatever their time"
    for cluster in findings.clusters:
        refs = ", ".join(f"log:{log_id}" for log_id in cluster.sample_log_ids[:3])
        lines.append(
            f"- {cluster.service.value} {cluster.error_code or '(no code)'} x{cluster.count} "
            f"first {cluster.first_seen:{clock}} last {cluster.last_seen:{clock}} [{refs}] "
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
    return untrusted(
        "incident",
        f"{incident.incident_id} [{incident.severity.value}] {incident.title}\n"
        f"{incident.symptom}\nreported {incident.reported_at:%Y-%m-%d %H:%M}Z",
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
