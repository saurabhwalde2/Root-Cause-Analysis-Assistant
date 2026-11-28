"""Read-only log, trace, topology and change tools. Typed args in, fixed parameterised SQL out.

All functions take a connection for rca_agent_ro (SELECT only, 5 s statement timeout).
"""

from datetime import datetime, timedelta
from typing import Any

import psycopg
from pydantic import BaseModel

from rca.schemas.tools import (
    DeployEventsArgs,
    ErrorSummaryArgs,
    FailingSpansArgs,
    QueryLogsArgs,
    ServiceGraphArgs,
    TraceArgs,
)
from rca.taxonomy import ERROR_CODES

BASELINE_LOOKBACK = timedelta(minutes=120)


class LogLine(BaseModel):
    log_id: int
    ts: datetime
    service: str
    host: str | None = None
    level: str
    error_code: str | None
    message: str
    correlation_id: str | None
    latency_ms: int | None


class ClusterRow(BaseModel):
    service: str
    level: str
    error_code: str | None
    count: int
    first_seen: datetime
    last_seen: datetime
    sample_log_ids: list[int]
    sample_message: str
    benign: bool


class LatencyRow(BaseModel):
    service: str
    baseline_p95_ms: int
    window_p95_ms: int


class ErrorSummary(BaseModel):
    total_events: int
    error_events: int
    clusters: list[ClusterRow]
    latency: list[LatencyRow]


class FailingSpan(BaseModel):
    log_id: int
    ts: datetime
    service: str
    level: str
    error_code: str | None
    message: str
    correlation_id: str
    latency_ms: int | None
    baseline_p95_ms: float | None


class FailingSpans(BaseModel):
    spans: list[FailingSpan]
    baseline_p95_ms: dict[str, float]
    untraced_signals: dict[str, int]  # service -> error/fatal/coded-warning lines without a trace


def _is_benign(code: str | None) -> bool:
    return bool(code and code in ERROR_CODES and ERROR_CODES[code].benign)


def get_error_summary(args: ErrorSummaryArgs, conn: psycopg.Connection) -> ErrorSummary:
    """Cluster WARN/ERROR/FATAL lines by (service, level, error code); add latency shifts."""
    totals = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE level IN ('ERROR','FATAL')) "
        "FROM app.log_events WHERE ts BETWEEN %s AND %s",
        (args.start, args.end),
    ).fetchone()
    rows = conn.execute(
        """
        SELECT service_id, level, error_code, count(*), min(ts), max(ts),
               (array_agg(log_id ORDER BY ts))[1:5], (array_agg(message ORDER BY ts))[1]
        FROM app.log_events
        WHERE ts BETWEEN %s AND %s AND level IN ('WARN', 'ERROR', 'FATAL')
        GROUP BY service_id, level, error_code
        ORDER BY min(ts)
        LIMIT 40
        """,
        (args.start, args.end),
    ).fetchall()
    clusters = [
        ClusterRow(
            service=s,
            level=lvl,
            error_code=code,
            count=n,
            first_seen=first,
            last_seen=last,
            sample_log_ids=list(ids),
            sample_message=msg[:300],
            benign=_is_benign(code),
        )
        for s, lvl, code, n, first, last, ids, msg in rows
    ]
    lat = conn.execute(
        """
        SELECT service_id,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                 FILTER (WHERE ts < %(start)s),
               percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                 FILTER (WHERE ts >= %(start)s)
        FROM app.log_events
        WHERE ts BETWEEN %(base)s AND %(end)s AND latency_ms IS NOT NULL
          AND correlation_id IS NOT NULL
        GROUP BY service_id
        """,
        {"start": args.start, "end": args.end, "base": args.start - BASELINE_LOOKBACK},
    ).fetchall()
    latency = [
        LatencyRow(service=s, baseline_p95_ms=int(b), window_p95_ms=int(w))
        for s, b, w in lat
        if b is not None and w is not None
    ]
    return ErrorSummary(
        total_events=totals[0], error_events=totals[1], clusters=clusters, latency=latency
    )


def query_logs(args: QueryLogsArgs, conn: psycopg.Connection) -> list[LogLine]:
    """Raw lines for one service in a window (at most 200)."""
    rows = conn.execute(
        """
        SELECT log_id, ts, service_id, host, level, error_code, message, correlation_id, latency_ms
        FROM app.log_events
        WHERE service_id = %(svc)s AND ts BETWEEN %(start)s AND %(end)s
          AND (%(level)s::text IS NULL OR level = %(level)s)
          AND (%(code)s::text IS NULL OR error_code = %(code)s)
        ORDER BY ts
        LIMIT %(limit)s
        """,
        {
            "svc": args.service.value,
            "start": args.start,
            "end": args.end,
            "level": args.level,
            "code": args.error_code,
            "limit": args.limit,
        },
    ).fetchall()
    return [_line(r) for r in rows]


def get_trace(args: TraceArgs, conn: psycopg.Connection) -> list[LogLine]:
    """Every line carrying one correlation ID, oldest first."""
    rows = conn.execute(
        "SELECT log_id, ts, service_id, host, level, error_code, message, correlation_id, "
        "latency_ms FROM app.log_events WHERE correlation_id = %s ORDER BY ts LIMIT 200",
        (args.correlation_id,),
    ).fetchall()
    return [_line(r) for r in rows]


def get_failing_spans(
    args: FailingSpansArgs, conn: psycopg.Connection, latency_k: float = 3.0
) -> FailingSpans:
    """Spans that errored, or ran >= latency_k x their service's baseline p95 (and >= 100 ms)."""
    params = {
        "start": args.start,
        "end": args.end,
        "base": args.start - BASELINE_LOOKBACK,
        "k": latency_k,
    }
    base = dict(
        conn.execute(
            """
            SELECT service_id, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
            FROM app.log_events
            WHERE ts >= %(base)s AND ts < %(start)s AND level = 'INFO'
              AND latency_ms IS NOT NULL AND correlation_id IS NOT NULL
            GROUP BY service_id
            """,
            params,
        ).fetchall()
    )
    rows = conn.execute(
        """
        WITH b AS (
          SELECT service_id, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95
          FROM app.log_events
          WHERE ts >= %(base)s AND ts < %(start)s AND level = 'INFO'
            AND latency_ms IS NOT NULL AND correlation_id IS NOT NULL
          GROUP BY service_id)
        SELECT l.log_id, l.ts, l.service_id, l.level, l.error_code, l.message, l.correlation_id,
               l.latency_ms, b.p95
        FROM app.log_events l LEFT JOIN b USING (service_id)
        WHERE l.ts BETWEEN %(start)s AND %(end)s AND l.correlation_id IS NOT NULL
          AND (l.level IN ('ERROR', 'FATAL')
               OR (b.p95 IS NOT NULL AND l.latency_ms >= GREATEST(100, %(k)s * b.p95)))
        ORDER BY l.ts
        LIMIT 5000
        """,
        params,
    ).fetchall()
    spans = [
        FailingSpan(
            log_id=i,
            ts=ts,
            service=s,
            level=lvl,
            error_code=code,
            message=msg[:300],
            correlation_id=corr,
            latency_ms=lat,
            baseline_p95_ms=p95,
        )
        for i, ts, s, lvl, code, msg, corr, lat, p95 in rows
        if not _is_benign(code)
    ]
    untraced = dict(
        conn.execute(
            """
            SELECT service_id, count(*) FROM app.log_events
            WHERE ts BETWEEN %(start)s AND %(end)s AND correlation_id IS NULL
              AND (level IN ('ERROR', 'FATAL') OR (level = 'WARN' AND error_code IS NOT NULL))
            GROUP BY service_id
            """,
            params,
        ).fetchall()
    )
    return FailingSpans(
        spans=spans,
        baseline_p95_ms={k: float(v) for k, v in base.items()},
        untraced_signals=untraced,
    )


def get_service_graph(_: ServiceGraphArgs, conn: psycopg.Connection) -> list[dict[str, Any]]:
    """The service catalogue."""
    rows = conn.execute(
        "SELECT service_id, tier, owner_team, depends_on FROM app.services ORDER BY service_id"
    ).fetchall()
    return [
        {"service": s, "tier": t, "owner_team": o, "depends_on": list(d)} for s, t, o, d in rows
    ]


def get_deploy_events(args: DeployEventsArgs, conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Change events in a window, optionally for some services only."""
    rows = conn.execute(
        """
        SELECT change_id, ts, service_id, change_type, version, details
        FROM app.change_events
        WHERE ts BETWEEN %(start)s AND %(end)s
          AND (cardinality(%(svcs)s::text[]) = 0 OR service_id = ANY(%(svcs)s::text[]))
        ORDER BY ts
        """,
        {"start": args.start, "end": args.end, "svcs": [s.value for s in args.services]},
    ).fetchall()
    return [
        {"change_id": c, "ts": ts, "service": s, "change_type": t, "version": v, "details": d}
        for c, ts, s, t, v, d in rows
    ]


def _line(r: tuple) -> LogLine:
    log_id, ts, svc, host, level, code, msg, corr, lat = r
    return LogLine(
        log_id=log_id,
        ts=ts,
        service=svc,
        host=host,
        level=level,
        error_code=code,
        message=msg[:300],
        correlation_id=corr,
        latency_ms=lat,
    )
