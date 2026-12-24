"""Dashboard rules: each incident has one diagnosis status, from its latest run, and one
resolution, from the incident status engineers set."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from rca.services.dashboard import (
    MAX_TREND_POINTS,
    STATUSES,
    incident_status,
    resolution,
    severity_level,
    summarize,
    trend,
)


def row(run_status: str | None = None, decision: str | None = None, **extra) -> dict:
    """An incident_overview row with the given run status and latest review."""
    return {
        "incident_id": "INC-1001",
        "title": "Checkout failing",
        "severity": "SEV2",
        "reported_at": "2026-11-02T10:41:00Z",
        "run_status": run_status,
        "review_decision": decision,
        **extra,
    }


@pytest.mark.parametrize(
    ("run_status", "decision", "stale", "expected"),
    [
        (None, None, False, "not_analysed"),
        ("running", None, False, "active"),
        ("running", None, True, "failed"),
        ("failed", None, False, "failed"),
        ("awaiting_review", None, False, "awaiting_review"),
        ("completed", None, False, "resolved"),
        ("completed", "approved", False, "resolved"),
        ("completed", "corrected", False, "resolved"),
        ("completed", "rejected", False, "rejected"),
    ],
)
def test_incident_status(run_status, decision, stale, expected) -> None:
    assert incident_status(row(run_status, decision), stale=stale) == expected


def test_summary_counts_every_incident_once() -> None:
    rows = [row(), row("running"), row("completed", "rejected"), row("completed")]
    statuses = [incident_status(r) for r in rows]
    summary = summarize(rows, statuses)
    assert summary["total"] == 4
    assert sum(summary["counts"].values()) == 4
    assert summary["counts"]["active"] == 1
    assert summary["counts"]["resolved"] == 1
    assert summary["unresolved"] == 4  # no engineer has set a status: every incident is open
    assert summary["by_severity"]["SEV2"]["resolved"] == 1
    assert set(summary["counts"]) == set(STATUSES)


def test_corrected_review_replaces_the_reported_diagnosis() -> None:
    corrected = row(
        "completed",
        "corrected",
        root_cause_category="CACHE_TIMEOUT",
        origin_service="cache",
        corrected_category="DB_POOL_EXHAUSTION",
        corrected_origin="orders-db",
        confidence=Decimal("0.55"),
    )
    item = summarize([corrected], ["resolved"])["incidents"][0]
    assert item["root_cause_category"] == "DB_POOL_EXHAUSTION"
    assert item["origin_service"] == "orders-db"
    assert item["confidence"] == 0.55 and isinstance(item["confidence"], float)


def test_unknown_severity_still_counts() -> None:
    summary = summarize([row(severity="SEV5")], ["not_analysed"])
    assert summary["by_severity"]["SEV5"]["not_analysed"] == 1


@pytest.mark.parametrize(
    ("severity", "level"),
    [("SEV1", "critical"), ("SEV2", "high"), ("SEV3", "medium"), ("SEV4", "low"), ("X", "unknown")],
)
def test_severity_level(severity, level) -> None:
    assert severity_level(severity) == level


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("resolved", "resolved"),
        ("in_progress", "in_progress"),
        ("open", "unresolved"),
        (None, "unresolved"),  # a row from before migration 0002
    ],
)
def test_every_incident_status_has_one_resolution(status, expected) -> None:
    assert resolution(status) == expected


def test_summary_splits_each_level_by_the_status_engineers_set() -> None:
    changed = "2026-11-03T08:00:00Z"
    rows = [
        row(severity="SEV1", incident_status="open"),
        row("completed", "approved", severity="SEV1", incident_status="in_progress"),
        row(severity="SEV1", incident_status="resolved", status_changed_at=changed),
        row("completed", severity="SEV4", incident_status="resolved", status_changed_at=changed),
    ]
    summary = summarize(rows, [incident_status(r) for r in rows])
    assert summary["by_level"]["critical"] == {"resolved": 1, "in_progress": 1, "unresolved": 1}
    assert summary["by_level"]["low"] == {"resolved": 1, "in_progress": 0, "unresolved": 0}
    assert summary["resolutions"] == {"resolved": 2, "in_progress": 1, "unresolved": 1}
    # An approved diagnosis alone does not resolve an incident; the engineer's status does,
    # even for one never analysed.
    assert [item["incident_status"] for item in summary["incidents"]] == [
        "open",
        "in_progress",
        "resolved",
        "resolved",
    ]
    resolved_at = [item["resolved_at"] for item in summary["incidents"]]
    assert resolved_at == [None, None, changed, changed]


def item(reported: str, level: str = "high", resolved: str | None = None) -> dict:
    """A summarized incident with just the fields the trend reads."""
    return {"reported_at": reported, "severity_level": level, "resolved_at": resolved}


def test_trend_fills_empty_days_and_tracks_the_open_backlog() -> None:
    points = trend(
        [
            item("2026-11-01T04:00:00Z", "critical"),
            item("2026-11-01T05:00:00Z", resolved="2026-11-03T06:00:00Z"),
            item("2026-11-03T07:00:00Z", "low"),
        ],
        "day",
    )
    assert [point["period"].day for point in points] == [1, 2, 3]
    assert [point["reported"] for point in points] == [2, 0, 1]
    assert [point["resolved"] for point in points] == [0, 0, 1]
    assert [point["open"] for point in points] == [2, 2, 2]
    assert points[0]["critical"] == 1 and points[0]["high"] == 1
    assert points[2]["low"] == 1


def test_trend_counts_hours_in_india_time() -> None:
    # 18:45 UTC is 00:15 IST the next day, so it lands in the next day's first hour.
    points = trend([item("2026-11-01T18:45:00Z"), item("2026-11-01T19:40:00Z")], "hour")
    assert [point["period"].isoformat() for point in points] == [
        "2026-11-02T00:00:00+05:30",
        "2026-11-02T01:00:00+05:30",
    ]
    day = trend([item("2026-11-01T18:45:00Z")], "day")
    assert day[0]["period"].isoformat() == "2026-11-02T00:00:00+05:30"


def test_trend_counts_days_in_the_chosen_zone_across_a_clock_change() -> None:
    # London goes back an hour on 25 October 2026, so that day lasts 25 hours.
    london = ZoneInfo("Europe/London")
    reports = [item("2026-10-24T22:30:00Z"), item("2026-10-24T23:30:00Z")]
    points = trend([*reports, item("2026-10-26T00:30:00Z")], "day", london)
    assert [(p["period"].day, p["reported"]) for p in points] == [(24, 1), (25, 1), (26, 1)]
    hours = trend([item("2026-10-25T00:30:00Z"), item("2026-10-25T01:30:00Z")], "hour", london)
    assert [(p["period"].hour, p["reported"]) for p in hours] == [(1, 2)]  # 01:30 came twice


def test_trend_keeps_the_latest_periods_and_carries_older_ones_into_the_backlog() -> None:
    latest = datetime(2026, 11, 3, tzinfo=UTC)
    ancient = latest - timedelta(days=4000)
    points = trend([item(ancient.isoformat()), item(latest.isoformat())], "hour")
    assert len(points) == MAX_TREND_POINTS
    assert points[0]["reported"] == 0 and points[0]["open"] == 1  # the old one is still open
    assert points[-1]["reported"] == 1 and points[-1]["open"] == 2


def test_hourly_trend_keeps_reports_analysed_weeks_later() -> None:
    # Reported early in November, analysed in mid-December, as on the seeded data.
    points = trend(
        [
            item("2026-11-01T05:00:00Z"),
            item("2026-11-02T05:00:00Z", "critical", resolved="2026-12-16T10:00:00Z"),
        ],
        "hour",
    )
    assert sum(point["reported"] for point in points) == 2
    assert sum(point["resolved"] for point in points) == 1
    assert points[-1]["open"] == 1


def test_a_future_dated_incident_never_lowers_the_backlog_early() -> None:
    points = trend(
        [
            item("2026-11-01T05:00:00Z"),  # still open throughout
            item("2027-01-05T05:00:00Z", resolved="2026-12-16T10:00:00Z"),
        ],
        "day",
    )
    assert min(point["open"] for point in points) == 1
    assert points[-1]["reported"] == 1 and points[-1]["resolved"] == 1


def test_trend_of_nothing_is_empty() -> None:
    assert trend([], "day") == []
