"""Error Correlation agent (deterministic): which service fails first, and how did it spread?

For every failing request (correlation ID) the earliest failing span is found:
- an error span fails at its timestamp;
- a slow span (>= k x its service's baseline p95) fails when it *should* have finished:
  start + k x p95, where start = timestamp - latency. A hung dependency is therefore caught
  before its callers time out, even though its own log line is written last.
Spans within the clock-skew tolerance count as simultaneous; the deeper dependency wins.
The most common first failure is the origin. If the origin's errors blame a dependency that
cannot log for itself (an external provider, a pod that was OOM-killed), the blame moves there.
Categories are deliberately not assigned here: that needs the knowledge base.
"""

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport, Hypothesis, LogFindings, TimelineEntry
from rca.schemas.incident import IncidentInput
from rca.taxonomy import ERROR_CODES, SERVICES, RootCauseCategory, ServiceId, dependency_depth
from rca.tools.log_tools import FailingSpan, FailingSpans

AGENT = "error_correlation"
_BLAME = re.compile(r"(?:call to|upstream|downstream call to)\s+([a-z][a-z-]+)")


def run(inp: IncidentInput, findings: LogFindings, ctx: AgentContext) -> CorrelationReport:
    data: FailingSpans = ctx.tools.call(
        AGENT,
        "get_failing_spans",
        {"start": findings.window_start, "end": findings.window_end},
        ctx.step_id,
    )
    tol = timedelta(milliseconds=ctx.settings.skew_tolerance_ms)
    k = ctx.settings.latency_anomaly_k
    traces: dict[str, list[tuple[datetime, FailingSpan]]] = defaultdict(list)
    for span in data.spans:
        if span.service not in ServiceId._value2member_map_:
            continue
        traces[span.correlation_id].append((_fail_time(span, k), span))

    firsts: list[FailingSpan] = [_first(spans, tol) for spans in traces.values()]
    if not firsts:
        return _untraced(findings, data)

    counts = Counter(s.service for s in firsts)
    origin_name, n = counts.most_common(1)[0]
    origin = _follow_blame(ServiceId(origin_name), firsts, data)
    share = n / len(firsts)
    pattern = _pattern(counts, firsts, origin, len(firsts))

    origin_spans = [s for s in firsts if s.service == origin_name]
    first_error = min((_fail_time(s, k) for s in origin_spans), default=None)
    suspects = [origin, *(ServiceId(s) for s in counts)]
    return CorrelationReport(
        recent_changes=_recent_changes(ctx, suspects, first_error),
        origin_service=origin,
        origin_share=round(share, 3),
        pattern=pattern,
        first_error_at=first_error,
        timeline=_timeline(traces, k)[:20],
        hypotheses=_hypotheses(counts, firsts, origin, origin_name, len(firsts)),
        traces_examined=len(firsts),
    )


def _recent_changes(
    ctx: AgentContext, services: list[ServiceId], first_error: datetime | None
) -> list[str]:
    """IDs of changes on the suspected services shortly before the first error (routing input)."""
    if first_error is None:
        return []
    lookback = timedelta(minutes=ctx.settings.change_lookback_min)
    rows = ctx.tools.call(
        AGENT,
        "get_deploy_events",
        {
            "start": first_error - lookback,
            "end": first_error,
            "services": list(dict.fromkeys(s.value for s in services)),
        },
        ctx.step_id,
    )
    return [r["change_id"] for r in rows]


def _fail_time(span: FailingSpan, k: float) -> datetime:
    if span.level in ("ERROR", "FATAL") or not span.latency_ms or not span.baseline_p95_ms:
        return span.ts
    started = span.ts - timedelta(milliseconds=span.latency_ms)
    return min(span.ts, started + timedelta(milliseconds=k * span.baseline_p95_ms))


def _first(spans: list[tuple[datetime, FailingSpan]], tol: timedelta) -> FailingSpan:
    spans.sort(key=lambda p: p[0])
    t0 = spans[0][0]
    tied = [s for t, s in spans if t - t0 <= tol]
    return max(tied, key=lambda s: (dependency_depth(ServiceId(s.service)), -s.log_id))


def _follow_blame(origin: ServiceId, firsts: list[FailingSpan], data: FailingSpans) -> ServiceId:
    """Move the origin to a dependency its errors blame, if that dependency has no voice."""
    for _ in range(3):
        spans = [s for s in firsts if s.service == origin.value]
        codes = Counter(s.error_code for s in spans if s.error_code)
        if codes:
            top = ERROR_CODES.get(codes.most_common(1)[0][0])
            if top and top.points_to and not SERVICES[top.points_to].emits_logs:
                return top.points_to
        targets = Counter(m.group(1) for s in spans if (m := _BLAME.search(s.message)))
        if not targets:
            return origin
        target, hits = targets.most_common(1)[0]
        if target not in ServiceId._value2member_map_ or hits < len(spans) / 2:
            return origin
        if data.untraced_signals.get(target, 0) > 0:  # e.g. OOM kills logged without a trace
            origin = ServiceId(target)
            continue
        return origin
    return origin


def _pattern(counts: Counter, firsts: list[FailingSpan], origin: ServiceId, total: int) -> str:
    share = counts.most_common(1)[0][1] / total
    if len(counts) > 1:
        second, n2 = counts.most_common(2)[1]
        unrelated = not _related(ServiceId(second), origin)
        if n2 / total >= 0.25 and unrelated:
            return "multiple_independent"
    if share < 0.5:
        return "unclear"
    failing_services = {s.service for s in firsts}
    if dependency_depth(origin) >= 2 or len(failing_services) >= 3:
        return "cascading"
    return "single"


def _related(a: ServiceId, b: ServiceId) -> bool:
    def downstream(s: ServiceId, seen: set[ServiceId]) -> set[ServiceId]:
        for d in SERVICES[s].depends_on:
            if d not in seen:
                seen.add(d)
                downstream(d, seen)
        return seen

    return a in downstream(b, set()) or b in downstream(a, set())


def _timeline(traces: dict, k: float) -> list[TimelineEntry]:
    first_by_service: dict[str, tuple[datetime, FailingSpan]] = {}
    for spans in traces.values():
        for t, s in spans:
            if s.service not in first_by_service or t < first_by_service[s.service][0]:
                first_by_service[s.service] = (t, s)
    return [
        TimelineEntry(
            ts=t,
            service=ServiceId(s.service),
            signal=s.error_code or ("latency" if s.level != "ERROR" else "error"),
            ref_id=f"log:{s.log_id}",
        )
        for t, s in sorted(first_by_service.values(), key=lambda p: p[0])
    ]


def _hypotheses(
    counts: Counter, firsts: list[FailingSpan], origin: ServiceId, origin_name: str, total: int
) -> list[Hypothesis]:
    out: list[Hypothesis] = []
    for name, n in counts.most_common(3):
        spans = [s for s in firsts if s.service == name]
        codes = Counter(s.error_code or "slow response" for s in spans).most_common(2)
        svc = origin if name == origin_name else ServiceId(name)
        via = f" (blamed by {name})" if svc.value != name else ""
        statement = (
            f"{svc.value}{via} fails first in {n} of {total} failing requests "
            f"({', '.join(c for c, _ in codes)})"
        )
        out.append(
            Hypothesis(
                statement=statement[:300],
                category=RootCauseCategory.UNKNOWN,
                origin_service=svc,
                supporting_refs=[f"log:{spans[0].log_id}"],
                score=round(n / total, 3),
            )
        )
    return out


def _untraced(findings: LogFindings, data: FailingSpans) -> CorrelationReport:
    """No failing requests (e.g. consumer lag): fall back to the loudest non-benign cluster."""
    if not findings.clusters:
        return CorrelationReport(
            origin_service=None, origin_share=0.0, pattern="unclear", first_error_at=None
        )
    loud = Counter()
    for c in findings.clusters:
        loud[c.service] += c.count
    origin = loud.most_common(1)[0][0]
    first = min(c.first_seen for c in findings.clusters if c.service == origin)
    cluster = next(c for c in findings.clusters if c.service == origin)
    return CorrelationReport(
        origin_service=origin,
        origin_share=1.0,
        pattern="single",
        first_error_at=first,
        timeline=[
            TimelineEntry(
                ts=first,
                service=origin,
                signal=cluster.error_code or "warning",
                ref_id=f"log:{cluster.sample_log_ids[0]}",
            )
        ],
        hypotheses=[
            Hypothesis(
                statement=f"{origin.value} shows {cluster.error_code or 'warnings'} "
                "with no failing user requests",
                category=RootCauseCategory.UNKNOWN,
                origin_service=origin,
                supporting_refs=[f"log:{cluster.sample_log_ids[0]}"],
                score=1.0,
            )
        ],
        traces_examined=0,
    )
