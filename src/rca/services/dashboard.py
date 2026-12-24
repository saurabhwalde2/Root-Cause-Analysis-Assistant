"""Incident figures for the dashboard: two separate answers per incident.

Incident status (open, in progress, resolved) is set by engineers in the UI and stored on the
incident: the assistant never applies fixes, so only a person can say the service recovered.
The resolved / in progress / unresolved split, the severity tiles and the trend use it.

Diagnosis status is worked out from the latest run and its review (`incident_status` below):
not analysed, active, awaiting review, failed, rejected, or "resolved", meaning the diagnosis
is settled (approved, corrected, or needing no review). `counts` and each row's `status` use it.
"""

from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

# Display order. Every incident falls in exactly one of these.
STATUSES = ("active", "awaiting_review", "rejected", "failed", "not_analysed", "resolved")
SEVERITIES = ("SEV1", "SEV2", "SEV3", "SEV4")

# The words support teams use for SEV1-SEV4. A severity outside the taxonomy (a hand-edited
# row) is shown as "unknown" rather than dropped, so the totals still add up.
SEVERITY_LEVELS = {"SEV1": "critical", "SEV2": "high", "SEV3": "medium", "SEV4": "low"}
LEVELS = ("critical", "high", "medium", "low")
UNKNOWN_LEVEL = "unknown"

# The three-way split the charts use, from the incident status engineers set.
RESOLUTIONS = ("resolved", "in_progress", "unresolved")
INCIDENT_RESOLUTION = {"open": "unresolved", "in_progress": "in_progress", "resolved": "resolved"}

Bucket = Literal["hour", "day"]
BUCKET_STEP = {"hour": timedelta(hours=1), "day": timedelta(days=1)}
# A custom incident can carry any reported_at, so the trend keeps only the latest periods;
# anything earlier is carried into the opening backlog.
# 90 days of hours: incidents are often analysed weeks after they were reported, and a shorter
# hourly window would start after every report and show nothing.
MAX_TREND_POINTS = 2160
# Trend periods are counted in India time, the zone the UI shows every timestamp in.
IST = ZoneInfo("Asia/Kolkata")


def incident_status(row: dict[str, Any], stale: bool = False) -> str:
    """The dashboard status of one incident row from `incident_overview`.

    `stale` marks a 'running' run with no live process behind it: it is shown as failed,
    which is what reading the run itself would record.
    """
    run_status = row.get("run_status")
    if run_status is None:
        return "not_analysed"
    if run_status == "running":
        return "failed" if stale else "active"
    if run_status in ("failed", "awaiting_review"):
        return run_status
    return "rejected" if row.get("review_decision") == "rejected" else "resolved"


def resolution(incident_status: str | None) -> str:
    """Resolved, in progress or unresolved, for an incident status set by engineers.

    A row with no status (before migration 0002) counts as open.
    """
    return INCIDENT_RESOLUTION.get(incident_status or "open", "unresolved")


def severity_level(severity: str) -> str:
    """Critical, high, medium or low for SEV1-SEV4; "unknown" for anything else."""
    return SEVERITY_LEVELS.get(severity, UNKNOWN_LEVEL)


def summarize(rows: list[dict[str, Any]], statuses: list[str]) -> dict[str, Any]:
    """Counts by status, severity and severity level, and one plain row per incident.

    `statuses[i]` is the diagnosis status of `rows[i]`; the resolution split comes from the
    row's `incident_status`. A corrected review replaces the report's category and origin
    service, since that is the diagnosis people agreed on.
    """
    counts = dict.fromkeys(STATUSES, 0)
    by_severity = {severity: dict.fromkeys(STATUSES, 0) for severity in SEVERITIES}
    by_level = {level: dict.fromkeys(RESOLUTIONS, 0) for level in LEVELS}
    incidents = []
    for row, status in zip(rows, statuses, strict=True):
        level = severity_level(row["severity"])
        outcome = resolution(row.get("incident_status"))
        counts[status] += 1
        by_severity.setdefault(row["severity"], dict.fromkeys(STATUSES, 0))[status] += 1
        by_level.setdefault(level, dict.fromkeys(RESOLUTIONS, 0))[outcome] += 1
        confidence = row.get("confidence")
        incidents.append(
            {
                "incident_id": row["incident_id"],
                "assigned_to": row.get("assigned_to"),
                "title": row["title"],
                "severity": row["severity"],
                "severity_level": level,
                "reported_at": row["reported_at"],
                "status": status,
                "incident_status": row.get("incident_status") or "open",
                "resolution": outcome,
                "resolved_at": row.get("status_changed_at") if outcome == "resolved" else None,
                "run_id": row.get("run_id"),
                "last_run_at": row.get("finished_at") or row.get("started_at"),
                "root_cause_category": row.get("corrected_category")
                or row.get("root_cause_category"),
                "origin_service": row.get("corrected_origin") or row.get("origin_service"),
                "confidence": float(confidence) if confidence is not None else None,
                "review_decision": row.get("review_decision"),
            }
        )
    resolutions = dict.fromkeys(RESOLUTIONS, 0)
    for level_counts in by_level.values():
        for outcome, count in level_counts.items():
            resolutions[outcome] += count
    return {
        "total": len(rows),
        "counts": counts,
        "unresolved": resolutions["unresolved"],
        "resolutions": resolutions,
        "by_severity": by_severity,
        "by_level": by_level,
        "incidents": incidents,
    }


def trend(
    incidents: list[dict[str, Any]], bucket: Bucket = "day", zone: ZoneInfo = IST
) -> list[dict[str, Any]]:
    """Reported and resolved incidents per period, with the open backlog at each period's end.

    `incidents` are the rows `summarize` returns. Every period from the first report to the
    last report or resolution is present, empty ones as zeros, so a line chart has no gaps.
    Each point has `period` (the period's start, in `zone`), one count per severity level
    reported in it, `reported`, `resolved`, and `open` (reported so far minus resolved so far).
    At most MAX_TREND_POINTS periods are returned, the latest ones.
    """
    reported = [(_period(item["reported_at"], bucket, zone), item) for item in incidents]
    # A resolution counts no earlier than its report: an incident typed in with a future date
    # and analysed today would otherwise lower the backlog before it was ever reported.
    resolved = [
        max(_period(item["resolved_at"], bucket, zone), _period(item["reported_at"], bucket, zone))
        for item in incidents
        if item.get("resolved_at")
    ]
    if not reported:
        return []
    last = max([period for period, _ in reported] + resolved)
    first = max(
        min(period for period, _ in reported),
        last - BUCKET_STEP[bucket] * (MAX_TREND_POINTS - 1),
    )
    carried = sum(period < first for period, _ in reported) - sum(p < first for p in resolved)
    points: dict[datetime, dict[str, Any]] = {}
    period = first
    while period <= last:
        points[period] = {"period": period, **dict.fromkeys(LEVELS, 0)}
        points[period].update(reported=0, resolved=0, open=0)
        period = _next_period(period, bucket)
    for period, item in reported:
        if period < first:
            continue
        point = points[period]
        point[item["severity_level"]] = point.get(item["severity_level"], 0) + 1
        point["reported"] += 1
    for period in resolved:
        if period >= first:
            points[period]["resolved"] += 1
    backlog = carried
    for point in points.values():
        backlog += point["reported"] - point["resolved"]
        point["open"] = backlog
    return list(points.values())


def _period(value: datetime | str, bucket: Bucket, zone: ZoneInfo) -> datetime:
    """The start of the hour or day `value` falls in, in `zone`."""
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    moment = moment.astimezone(zone)
    if bucket == "day":
        return moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return moment.replace(minute=0, second=0, microsecond=0)


def _next_period(period: datetime, bucket: Bucket) -> datetime:
    """The start of the following period, on the wall clock.

    So days stay whole when the clocks change, and an hour that comes twice is one period.
    """
    return period + BUCKET_STEP[bucket]
