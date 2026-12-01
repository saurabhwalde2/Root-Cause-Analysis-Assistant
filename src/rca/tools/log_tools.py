"""Read-only log, trace, topology and change tools: typed arguments in, fixed SQL out.

Every function takes a connection for rca_agent_ro (SELECT only, 5 s statement timeout). Rows
are mapped straight onto result models with psycopg's `class_row`, so SQL column aliases must
match the model field names.
"""

from datetime import datetime, timedelta
from typing import Any

import psycopg
from psycopg.rows import class_row, dict_row
from pydantic import BaseModel

from rca.schemas.tools import (
    DeployEventsArgs,
    ErrorSummaryArgs,
    FailingSpansArgs,
    QueryLogsArgs,
    ServiceGraphArgs,
    TraceArgs,
)
from rca.taxonomy import is_benign

MESSAGE_LIMIT = 300  # characters of a log message passed on to agents and prompts


class LogLine(BaseModel):
    """One log line as the agents see it (message already masked and shortened)."""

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
    """Lines sharing (service, level, error code) in a window, with samples."""

    service: str
    level: str
    error_code: str | None
    count: int
    first_seen: datetime
    last_seen: datetime
    sample_log_ids: list[int]
    sample_message: str
    benign: bool = False


class LatencyRow(BaseModel):
    """A service's p95 latency before the window and inside it."""

    service: str
    baseline_p95_ms: int
    window_p95_ms: int


class ErrorSummary(BaseModel):
    """Line counts, error clusters and latency per service for one window."""

    total_events: int
    error_events: int
    clusters: list[ClusterRow]
    latency: list[LatencyRow]


class FailingSpan(BaseModel):
    """A traced span that errored or ran unusually slowly, with its service's baseline p95."""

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
    """Failing spans in a window, plus failure signals that carry no trace ID."""

    spans: list[FailingSpan]
    untraced_signals: dict[str, int]  # service -> error/fatal/coded-warning lines without a trace


def get_error_summary(
    args: ErrorSummaryArgs, conn: psycopg.Connection, *, baseline_min: int
) -> ErrorSummary:
    """Cluster WARN/ERROR/FATAL lines by (service, level, error code), plus latency shifts.

    A service's normal latency is its p95 over the `baseline_min` minutes before the window.
    """
    total_events, error_events = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE level IN ('ERROR', 'FATAL')) "
        "FROM app.log_events WHERE ts BETWEEN %s AND %s",
        (args.start, args.end),
    ).fetchone()

    with conn.cursor(row_factory=class_row(ClusterRow)) as cursor:
        clusters = cursor.execute(
            """
            SELECT service_id AS service, level, error_code, count(*) AS count,
                   min(ts) AS first_seen, max(ts) AS last_seen,
                   (array_agg(log_id ORDER BY ts))[1:5] AS sample_log_ids,
                   left((array_agg(message ORDER BY ts))[1], %(message_limit)s) AS sample_message
            FROM app.log_events
            WHERE ts BETWEEN %(start)s AND %(end)s AND level IN ('WARN', 'ERROR', 'FATAL')
            GROUP BY service_id, level, error_code
            ORDER BY min(ts)
            LIMIT 40
            """,
            {"start": args.start, "end": args.end, "message_limit": MESSAGE_LIMIT},
        ).fetchall()
    for cluster in clusters:
        cluster.benign = is_benign(cluster.error_code)

    with conn.cursor(row_factory=class_row(LatencyRow)) as cursor:
        latency = cursor.execute(
            """
            SELECT service, baseline_p95_ms::int, window_p95_ms::int FROM (
              SELECT service_id AS service,
                     percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                       FILTER (WHERE ts < %(start)s) AS baseline_p95_ms,
                     percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                       FILTER (WHERE ts >= %(start)s) AS window_p95_ms
              FROM app.log_events
              WHERE ts BETWEEN %(baseline_start)s AND %(end)s
                AND latency_ms IS NOT NULL AND correlation_id IS NOT NULL
              GROUP BY service_id) per_service
            WHERE baseline_p95_ms IS NOT NULL AND window_p95_ms IS NOT NULL
            """,
            {
                "start": args.start,
                "end": args.end,
                "baseline_start": args.start - timedelta(minutes=baseline_min),
            },
        ).fetchall()

    return ErrorSummary(
        total_events=total_events, error_events=error_events, clusters=clusters, latency=latency
    )


def query_logs(args: QueryLogsArgs, conn: psycopg.Connection) -> list[LogLine]:
    """Raw lines for one service in a window, oldest first (at most `args.limit`, max 200)."""
    with conn.cursor(row_factory=class_row(LogLine)) as cursor:
        return cursor.execute(
            """
            SELECT log_id, ts, service_id AS service, host, level, error_code,
                   left(message, %(message_limit)s) AS message, correlation_id, latency_ms
            FROM app.log_events
            WHERE service_id = %(service)s AND ts BETWEEN %(start)s AND %(end)s
              AND (%(level)s::text IS NULL OR level = %(level)s)
              AND (%(code)s::text IS NULL OR error_code = %(code)s)
            ORDER BY ts
            LIMIT %(limit)s
            """,
            {
                "message_limit": MESSAGE_LIMIT,
                "service": args.service.value,
                "start": args.start,
                "end": args.end,
                "level": args.level,
                "code": args.error_code,
                "limit": args.limit,
            },
        ).fetchall()


def get_trace(args: TraceArgs, conn: psycopg.Connection) -> list[LogLine]:
    """Every line carrying one correlation ID, oldest first."""
    with conn.cursor(row_factory=class_row(LogLine)) as cursor:
        return cursor.execute(
            """
            SELECT log_id, ts, service_id AS service, host, level, error_code,
                   left(message, %(message_limit)s) AS message, correlation_id, latency_ms
            FROM app.log_events WHERE correlation_id = %(trace_id)s ORDER BY ts LIMIT 200
            """,
            {"trace_id": args.correlation_id, "message_limit": MESSAGE_LIMIT},
        ).fetchall()


def get_failing_spans(
    args: FailingSpansArgs, conn: psycopg.Connection, *, latency_k: float, baseline_min: int
) -> FailingSpans:
    """Spans that errored, or ran at least `latency_k` x their service's baseline p95.

    The baseline is the service's p95 over the `baseline_min` minutes before the window. Slow
    spans must also take at least 100 ms, so tiny services (redis at ~4 ms) don't turn ordinary
    jitter into "anomalies". Benign error codes are left out.
    """
    params = {
        "start": args.start,
        "end": args.end,
        "baseline_start": args.start - timedelta(minutes=baseline_min),
        "k": latency_k,
    }
    with conn.cursor(row_factory=class_row(FailingSpan)) as cursor:
        spans = cursor.execute(
            """
            WITH baseline AS (
              SELECT service_id, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95
              FROM app.log_events
              WHERE ts >= %(baseline_start)s AND ts < %(start)s AND level = 'INFO'
                AND latency_ms IS NOT NULL AND correlation_id IS NOT NULL
              GROUP BY service_id)
            SELECT l.log_id, l.ts, l.service_id AS service, l.level, l.error_code,
                   left(l.message, %(message_limit)s) AS message, l.correlation_id,
                   l.latency_ms, baseline.p95 AS baseline_p95_ms
            FROM app.log_events l LEFT JOIN baseline USING (service_id)
            WHERE l.ts BETWEEN %(start)s AND %(end)s AND l.correlation_id IS NOT NULL
              AND (l.level IN ('ERROR', 'FATAL')
                   OR (baseline.p95 IS NOT NULL
                       AND l.latency_ms >= GREATEST(100, %(k)s * baseline.p95)))
            ORDER BY l.ts
            LIMIT 5000
            """,
            {**params, "message_limit": MESSAGE_LIMIT},
        ).fetchall()

    untraced_rows = conn.execute(
        """
        SELECT service_id, count(*) FROM app.log_events
        WHERE ts BETWEEN %(start)s AND %(end)s AND correlation_id IS NULL
          AND (level IN ('ERROR', 'FATAL') OR (level = 'WARN' AND error_code IS NOT NULL))
        GROUP BY service_id
        """,
        params,
    ).fetchall()
    return FailingSpans(
        spans=[span for span in spans if not is_benign(span.error_code)],
        untraced_signals=dict(untraced_rows),
    )


def get_service_graph(_: ServiceGraphArgs, conn: psycopg.Connection) -> list[dict[str, Any]]:
    """The service catalogue: tier, owning team and dependencies of every service."""
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT service_id AS service, tier, owner_team, depends_on "
            "FROM app.services ORDER BY service_id"
        ).fetchall()


def get_deploy_events(args: DeployEventsArgs, conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Change events in a window, optionally for some services only."""
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            """
            SELECT change_id, ts, service_id AS service, change_type, version, details
            FROM app.change_events
            WHERE ts BETWEEN %(start)s AND %(end)s
              AND (cardinality(%(services)s::text[]) = 0
                   OR service_id = ANY(%(services)s::text[]))
            ORDER BY ts
            """,
            {
                "start": args.start,
                "end": args.end,
                "services": [service.value for service in args.services],
            },
        ).fetchall()
