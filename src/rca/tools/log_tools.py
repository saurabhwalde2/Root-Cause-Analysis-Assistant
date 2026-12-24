"""Read-only log, trace, topology and change tools: typed arguments in, fixed SQL out.

Every function takes a connection for rca_agent_ro (SELECT only, 5 s statement timeout). Rows
are mapped straight onto result models with psycopg's `class_row`, so SQL column aliases must
match the model field names.

Lines pasted into an incident are left out unless their paste is in `paste_ids`, which comes
from the run and never from the model's arguments. The error summary and the failing spans count
those lines whatever their time: a person chose them for this incident. `query_logs` keeps to the
times it is asked for.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import psycopg
from psycopg.rows import class_row, dict_row
from pydantic import BaseModel, Field

from rca.schemas.tools import (
    DeployEventsArgs,
    ErrorSummaryArgs,
    FailingSpansArgs,
    QueryLogsArgs,
    ServiceGraphArgs,
)
from rca.taxonomy import ERROR_CODES

MESSAGE_LIMIT = 300  # characters of a log message passed on to agents and prompts
# Row caps that keep one busy window from flooding an agent; hitting one sets `truncated`.
CLUSTER_LIMIT = 40
SPAN_LIMIT = 5000
DEPLOY_LIMIT = 50
# Distinct warning and error messages returned so each can be checked for injected
# instructions; the busiest seeded window has under 100. Passing the cap sets `truncated`, so a
# person reviews the report.
MESSAGE_SCAN_LIMIT = 2000
# Filtered or ranked in SQL, before a cap applies, so background noise cannot use up the cap.
BENIGN_CODES = sorted(code for code, entry in ERROR_CODES.items() if entry.benign)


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


class MessageRow(BaseModel):
    """One distinct warning or error message in a window: its earliest line and line count."""

    log_id: int
    message: str
    count: int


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
    # Every distinct WARN/ERROR/FATAL message, so instruction-like lines are found even when
    # they are not their cluster's sample.
    messages: list[MessageRow] = Field(default_factory=list)
    # More than CLUSTER_LIMIT non-benign clusters or MESSAGE_SCAN_LIMIT distinct messages: the
    # earliest are kept.
    truncated: bool = False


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
    truncated: bool = False  # more than SPAN_LIMIT failing spans: the earliest are kept


def get_error_summary(
    args: ErrorSummaryArgs,
    conn: psycopg.Connection,
    *,
    baseline_min: int,
    paste_ids: Sequence[int] = (),
) -> ErrorSummary:
    """Cluster WARN/ERROR/FATAL lines by (service, level, error code), plus latency shifts.

    A service's normal latency is its p95 over the `baseline_min` minutes before the window.
    At most CLUSTER_LIMIT clusters come back, oldest first. Benign ones are the first to go; of
    the rest, the earliest and the loudest are kept.
    """
    anytime = [] if args.window_only else list(paste_ids)
    total_events, error_events = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE level IN ('ERROR', 'FATAL')) "
        "FROM app.log_events WHERE (ts BETWEEN %s AND %s "
        "AND (paste_id IS NULL OR paste_id = ANY(%s))) OR paste_id = ANY(%s::bigint[])",
        (args.start, args.end, list(paste_ids), anytime),
    ).fetchone()

    with conn.cursor(row_factory=class_row(ClusterRow)) as cursor:
        clusters = cursor.execute(
            """
            SELECT * FROM (
              SELECT service_id AS service, level, error_code, count(*) AS count,
                     min(ts) AS first_seen, max(ts) AS last_seen,
                     (array_agg(log_id ORDER BY ts))[1:5] AS sample_log_ids,
                     left((array_agg(message ORDER BY ts))[1], %(message_limit)s)
                       AS sample_message,
                     (error_code = ANY(%(benign)s::text[])) IS TRUE AS benign
              FROM app.log_events
              WHERE level IN ('WARN', 'ERROR', 'FATAL')
                AND ((ts BETWEEN %(start)s AND %(end)s
                      AND (paste_id IS NULL OR paste_id = ANY(%(pastes)s)))
                     OR paste_id = ANY(%(anytime)s::bigint[]))
              GROUP BY service_id, level, error_code) clusters
            ORDER BY benign,
                     least(row_number() OVER (PARTITION BY benign ORDER BY first_seen),
                           row_number() OVER (PARTITION BY benign ORDER BY count DESC)),
                     first_seen
            LIMIT %(limit)s
            """,
            {
                "start": args.start,
                "pastes": list(paste_ids),
                "end": args.end,
                "anytime": anytime,
                "message_limit": MESSAGE_LIMIT,
                "benign": BENIGN_CODES,
                "limit": CLUSTER_LIMIT + 1,  # one extra row shows whether the cap was hit
            },
        ).fetchall()
    # Benign clusters sort last, so a dropped row that is benign means nothing relevant was lost.
    truncated = len(clusters) > CLUSTER_LIMIT and not clusters[CLUSTER_LIMIT].benign
    clusters = sorted(clusters[:CLUSTER_LIMIT], key=lambda cluster: cluster.first_seen)

    with conn.cursor(row_factory=class_row(MessageRow)) as cursor:
        messages = cursor.execute(
            """
            SELECT (array_agg(log_id ORDER BY ts))[1] AS log_id,
                   left(message, %(message_limit)s) AS message, count(*) AS count
            FROM app.log_events
            WHERE level IN ('WARN', 'ERROR', 'FATAL')
              AND ((ts BETWEEN %(start)s AND %(end)s
                    AND (paste_id IS NULL OR paste_id = ANY(%(pastes)s)))
                   OR paste_id = ANY(%(anytime)s::bigint[]))
            GROUP BY message
            ORDER BY min(ts)
            LIMIT %(limit)s
            """,
            {
                "start": args.start,
                "pastes": list(paste_ids),
                "end": args.end,
                "anytime": anytime,
                "message_limit": MESSAGE_LIMIT,
                "limit": MESSAGE_SCAN_LIMIT + 1,
            },
        ).fetchall()
    truncated = truncated or len(messages) > MESSAGE_SCAN_LIMIT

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
                AND (paste_id IS NULL OR paste_id = ANY(%(pastes)s))
              GROUP BY service_id) per_service
            WHERE baseline_p95_ms IS NOT NULL AND window_p95_ms IS NOT NULL
            """,
            {
                "start": args.start,
                "pastes": list(paste_ids),
                "end": args.end,
                "baseline_start": args.start - timedelta(minutes=baseline_min),
            },
        ).fetchall()

    return ErrorSummary(
        total_events=total_events,
        error_events=error_events,
        clusters=clusters,
        latency=latency,
        messages=messages[:MESSAGE_SCAN_LIMIT],
        truncated=truncated,
    )


def query_logs(
    args: QueryLogsArgs, conn: psycopg.Connection, *, paste_ids: Sequence[int] = ()
) -> list[LogLine]:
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
              AND (paste_id IS NULL OR paste_id = ANY(%(pastes)s))
            ORDER BY ts
            LIMIT %(limit)s
            """,
            {
                "message_limit": MESSAGE_LIMIT,
                "service": args.service.value,
                "start": args.start,
                "pastes": list(paste_ids),
                "end": args.end,
                "level": args.level,
                "code": args.error_code,
                "limit": args.limit,
            },
        ).fetchall()


def get_failing_spans(
    args: FailingSpansArgs,
    conn: psycopg.Connection,
    *,
    latency_k: float,
    baseline_min: int,
    paste_ids: Sequence[int] = (),
) -> FailingSpans:
    """Spans that errored, or ran at least `latency_k` x their service's baseline p95.

    The baseline is the service's p95 over the `baseline_min` minutes before the window. Slow
    spans must also take at least 100 ms, so tiny services (redis at ~4 ms) don't turn ordinary
    jitter into "anomalies". Benign error codes are left out. At most SPAN_LIMIT spans come
    back, oldest first.
    """
    params = {
        "start": args.start,
        "pastes": list(paste_ids),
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
                AND (paste_id IS NULL OR paste_id = ANY(%(pastes)s))
              GROUP BY service_id)
            SELECT l.log_id, l.ts, l.service_id AS service, l.level, l.error_code,
                   left(l.message, %(message_limit)s) AS message, l.correlation_id,
                   l.latency_ms, baseline.p95 AS baseline_p95_ms
            FROM app.log_events l LEFT JOIN baseline USING (service_id)
            WHERE l.correlation_id IS NOT NULL
              AND ((l.ts BETWEEN %(start)s AND %(end)s AND l.paste_id IS NULL)
                   OR l.paste_id = ANY(%(pastes)s))
              AND (l.error_code IS NULL OR NOT l.error_code = ANY(%(benign)s::text[]))
              AND (l.level IN ('ERROR', 'FATAL')
                   OR (baseline.p95 IS NOT NULL
                       AND l.latency_ms >= GREATEST(100, %(k)s * baseline.p95)))
            ORDER BY l.ts
            LIMIT %(limit)s
            """,
            {
                **params,
                "message_limit": MESSAGE_LIMIT,
                "benign": BENIGN_CODES,
                "limit": SPAN_LIMIT + 1,  # one extra row shows whether the cap was hit
            },
        ).fetchall()

    untraced_rows = conn.execute(
        """
        SELECT service_id, count(*) FROM app.log_events
        WHERE correlation_id IS NULL
          AND ((ts BETWEEN %(start)s AND %(end)s AND paste_id IS NULL)
               OR paste_id = ANY(%(pastes)s))
          AND (level IN ('ERROR', 'FATAL') OR (level = 'WARN' AND error_code IS NOT NULL))
        GROUP BY service_id
        """,
        params,
    ).fetchall()
    return FailingSpans(
        spans=spans[:SPAN_LIMIT],
        untraced_signals=dict(untraced_rows),
        truncated=len(spans) > SPAN_LIMIT,
    )


def get_service_graph(_: ServiceGraphArgs, conn: psycopg.Connection) -> list[dict[str, Any]]:
    """The service catalogue: tier, owning team and dependencies of every service."""
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT service_id AS service, tier, owner_team, depends_on "
            "FROM app.services ORDER BY service_id"
        ).fetchall()


def get_deploy_events(args: DeployEventsArgs, conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Change events in a window, optionally for some services only, oldest first.

    At most DEPLOY_LIMIT come back: the latest ones, which sit closest to the failure.
    """
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            """
            SELECT * FROM (
              SELECT change_id, ts, service_id AS service, change_type, version, details
              FROM app.change_events
              WHERE ts BETWEEN %(start)s AND %(end)s
                AND (cardinality(%(services)s::text[]) = 0
                     OR service_id = ANY(%(services)s::text[]))
              ORDER BY ts DESC
              LIMIT %(limit)s) latest
            ORDER BY ts
            """,
            {
                "start": args.start,
                "end": args.end,
                "services": [service.value for service in args.services],
                "limit": DEPLOY_LIMIT,
            },
        ).fetchall()
