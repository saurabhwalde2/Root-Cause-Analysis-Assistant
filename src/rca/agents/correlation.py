"""Error Correlation agent (deterministic): which service fails first, and how did it spread?

For every failing request (correlation ID) the earliest failing span is found:

* an error span fails at its timestamp;
* a slow span (at least k x its service's baseline p95) fails when it *should* have finished,
  i.e. start + k x p95, where start = timestamp - latency. A hung dependency is therefore
  caught before its callers time out, even though its own log line is written last.

Spans within the clock-skew tolerance count as simultaneous, and the deeper dependency wins.
The most common first failure is the origin. If the origin's errors blame a dependency that
cannot log for itself (an external provider, a pod that was OOM-killed), the blame moves there.

Categories are deliberately not assigned here: that knowledge comes from the knowledge base.
"""

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import NamedTuple

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport, Hypothesis, LogFindings, TimelineEntry
from rca.taxonomy import (
    SERVICES,
    RootCauseCategory,
    ServiceId,
    blamed_dependency,
    dependencies_of,
    dependency_depth,
    is_benign,
    parse_service,
)
from rca.tools.log_tools import FailingSpan, FailingSpans

AGENT = "error_correlation"
# Matches the service named in caller messages such as "call to inventory-service timed out".
_BLAME_IN_MESSAGE = re.compile(r"(?:call to|upstream|downstream call to)\s+([a-z][a-z-]+)")
MAX_BLAME_HOPS = 3


class TimedSpan(NamedTuple):
    """A failing span with the moment it counts as failed (see `_failure_time`)."""

    failed_at: datetime
    span: FailingSpan


def run(findings: LogFindings, ctx: AgentContext) -> CorrelationReport:
    """Find the origin service, the failure pattern and the timeline for the findings' window."""
    failing: FailingSpans = ctx.tools.call(
        AGENT,
        "get_failing_spans",
        {"start": findings.window_start, "end": findings.window_end},
        ctx.step_id,
    )
    latency_k = ctx.settings.latency_anomaly_k
    skew_tolerance = timedelta(milliseconds=ctx.settings.skew_tolerance_ms)

    spans_by_trace: dict[str, list[TimedSpan]] = defaultdict(list)
    for span in failing.spans:
        if parse_service(span.service) is not None:
            spans_by_trace[span.correlation_id].append(
                TimedSpan(_failure_time(span, latency_k), span)
            )

    first_failures = [_first_failure(spans, skew_tolerance) for spans in spans_by_trace.values()]
    if not first_failures:
        return _without_traces(findings)

    first_failure_counts = Counter(span.service for span in first_failures)
    loudest_first, loudest_count = first_failure_counts.most_common(1)[0]
    origin = _follow_blame(ServiceId(loudest_first), first_failures, failing.untraced_signals)
    total = len(first_failures)

    origin_spans = [span for span in first_failures if span.service == loudest_first]
    first_error = min((_failure_time(span, latency_k) for span in origin_spans), default=None)
    suspects = [origin, *(ServiceId(name) for name in first_failure_counts)]
    return CorrelationReport(
        origin_service=origin,
        origin_share=round(loudest_count / total, 3),
        pattern=_pattern(first_failure_counts, first_failures, origin, total),
        first_error_at=first_error,
        timeline=_timeline(spans_by_trace)[:20],
        hypotheses=_hypotheses(first_failure_counts, first_failures, origin, loudest_first),
        traces_examined=total,
        recent_changes=_recent_changes(ctx, suspects, first_error),
        truncated=failing.truncated,
    )


def _failure_time(span: FailingSpan, latency_k: float) -> datetime:
    """When a span should count as failed (see the module docstring)."""
    is_error = span.level in ("ERROR", "FATAL")
    if is_error or not span.latency_ms or not span.baseline_p95_ms:
        return span.ts
    started = span.ts - timedelta(milliseconds=span.latency_ms)
    should_have_finished = started + timedelta(milliseconds=latency_k * span.baseline_p95_ms)
    return min(span.ts, should_have_finished)


def _first_failure(spans: list[TimedSpan], skew_tolerance: timedelta) -> FailingSpan:
    """The span that failed first in one trace; near-ties go to the deepest dependency."""
    spans.sort(key=lambda timed: timed.failed_at)
    earliest = spans[0].failed_at
    tied = [timed.span for timed in spans if timed.failed_at - earliest <= skew_tolerance]
    return max(tied, key=lambda span: (dependency_depth(ServiceId(span.service)), -span.log_id))


def _follow_blame(
    origin: ServiceId, first_failures: list[FailingSpan], untraced_signals: dict[str, int]
) -> ServiceId:
    """Move the origin to a dependency its errors blame, if that dependency can't speak for itself.

    Two cases: the error code names an external dependency with no logs (PAY-5041 ->
    ext-payment-provider), or most error messages blame a service whose own failure signals
    have no trace (e.g. inventory pods killed for running out of memory).
    """
    for _ in range(MAX_BLAME_HOPS):
        spans = [span for span in first_failures if span.service == origin.value]
        codes = Counter(span.error_code for span in spans if span.error_code)
        if codes:
            blamed = blamed_dependency(codes.most_common(1)[0][0])
            if blamed is not None and not SERVICES[blamed].emits_logs:
                return blamed

        named_in_messages = Counter(
            match.group(1) for span in spans if (match := _BLAME_IN_MESSAGE.search(span.message))
        )
        if not named_in_messages:
            return origin
        target_name, mentions = named_in_messages.most_common(1)[0]
        target = parse_service(target_name)
        if target is None or mentions < len(spans) / 2:
            return origin
        if untraced_signals.get(target.value, 0) == 0:
            return origin
        origin = target  # keep following: the blamed service may blame someone else
    return origin


def _pattern(
    first_failure_counts: Counter[str],
    first_failures: list[FailingSpan],
    origin: ServiceId,
    total: int,
) -> str:
    """Label the failure: single, cascading, multiple_independent or unclear.

    Two origins count as independent when the runner-up starts a quarter of the failing
    requests and neither service depends on the other.
    """
    top_share = first_failure_counts.most_common(1)[0][1] / total
    if len(first_failure_counts) > 1:
        runner_up, runner_up_count = first_failure_counts.most_common(2)[1]
        unrelated = not _related(ServiceId(runner_up), origin)
        if runner_up_count / total >= 0.25 and unrelated:
            return "multiple_independent"
    if top_share < 0.5:
        return "unclear"
    failing_services = {span.service for span in first_failures}
    if dependency_depth(origin) >= 2 or len(failing_services) >= 3:
        return "cascading"
    return "single"


def _related(service: ServiceId, other: ServiceId) -> bool:
    """True if one service depends (directly or indirectly) on the other."""
    return service in dependencies_of(other) or other in dependencies_of(service)


def _timeline(spans_by_trace: dict[str, list[TimedSpan]]) -> list[TimelineEntry]:
    """Each failing service's first failure across all traces, in time order."""
    first_by_service: dict[str, TimedSpan] = {}
    for spans in spans_by_trace.values():
        for timed in spans:
            current = first_by_service.get(timed.span.service)
            if current is None or timed.failed_at < current.failed_at:
                first_by_service[timed.span.service] = timed
    entries = []
    for timed in sorted(first_by_service.values(), key=lambda timed: timed.failed_at):
        span = timed.span
        failed_loudly = span.level in ("ERROR", "FATAL")
        signal = span.error_code or ("error" if failed_loudly else "latency")
        entries.append(
            TimelineEntry(
                ts=timed.failed_at,
                service=ServiceId(span.service),
                signal=signal,
                ref_id=f"log:{span.log_id}",
            )
        )
    return entries


def _hypotheses(
    first_failure_counts: Counter[str],
    first_failures: list[FailingSpan],
    origin: ServiceId,
    loudest_first: str,
) -> list[Hypothesis]:
    """Up to three origin hypotheses, most frequent first. Categories come later, from the KB."""
    total = len(first_failures)
    hypotheses: list[Hypothesis] = []
    for service_name, count in first_failure_counts.most_common(3):
        spans = [span for span in first_failures if span.service == service_name]
        signals = Counter(span.error_code or "slow response" for span in spans).most_common(2)
        service = origin if service_name == loudest_first else ServiceId(service_name)
        blamed_by = f" (blamed by {service_name})" if service.value != service_name else ""
        signal_list = ", ".join(signal for signal, _ in signals)
        statement = (
            f"{service.value}{blamed_by} fails first in {count} of {total} failing requests "
            f"({signal_list})"
        )
        hypotheses.append(
            Hypothesis(
                statement=statement[:300],
                category=RootCauseCategory.UNKNOWN,
                origin_service=service,
                supporting_refs=[f"log:{spans[0].log_id}"],
                score=round(count / total, 3),
            )
        )
    return hypotheses


def _recent_changes(
    ctx: AgentContext, services: list[ServiceId], first_error: datetime | None
) -> list[str]:
    """IDs of changes on the suspected services shortly before the first error.

    The router uses these to decide whether the Change Analyzer should run.
    """
    if first_error is None:
        return []
    lookback = timedelta(minutes=ctx.settings.change_lookback_min)
    rows = ctx.tools.call(
        AGENT,
        "get_deploy_events",
        {
            "start": first_error - lookback,
            "end": first_error,
            "services": list(dict.fromkeys(service.value for service in services)),
        },
        ctx.step_id,
    )
    return [row["change_id"] for row in rows]


def _without_traces(findings: LogFindings) -> CorrelationReport:
    """No failing requests (e.g. consumer lag): the loudest coded, non-benign cluster is the origin.

    Warnings without a code (a retry that succeeded, a disk-usage note) are not a fault on their
    own, so a quiet window names no origin rather than the chattiest service.
    """
    problems = [
        cluster
        for cluster in findings.clusters
        if cluster.error_code and not is_benign(cluster.error_code)
    ]
    if not problems:
        return CorrelationReport(
            origin_service=None, origin_share=0.0, pattern="unclear", first_error_at=None
        )
    volume_by_service: Counter[ServiceId] = Counter()
    for cluster in problems:
        volume_by_service[cluster.service] += cluster.count
    origin = volume_by_service.most_common(1)[0][0]
    origin_clusters = [cluster for cluster in problems if cluster.service == origin]
    first_seen = min(cluster.first_seen for cluster in origin_clusters)
    cluster = origin_clusters[0]
    signal = cluster.error_code
    reference = f"log:{cluster.sample_log_ids[0]}"
    return CorrelationReport(
        origin_service=origin,
        origin_share=1.0,
        pattern="single",
        first_error_at=first_seen,
        timeline=[TimelineEntry(ts=first_seen, service=origin, signal=signal, ref_id=reference)],
        hypotheses=[
            Hypothesis(
                statement=(
                    f"{origin.value} shows {cluster.error_code} with no failing user requests"
                ),
                category=RootCauseCategory.UNKNOWN,
                origin_service=origin,
                supporting_refs=[reference],
                score=1.0,
            )
        ],
        traces_examined=0,
    )
