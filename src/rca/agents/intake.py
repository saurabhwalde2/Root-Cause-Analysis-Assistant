"""Intake: turn a stored or submitted incident into the agents' IncidentInput.

The analysis window comes from the structured `reported_at`, never from times written in the
ticket text (which may use any time zone).
"""

from datetime import datetime, timedelta

from rca.config import Settings
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.taxonomy import ServiceId, Severity


def analysis_window(reported_at: datetime, s: Settings) -> TimeWindow:
    return TimeWindow(
        start=reported_at - timedelta(minutes=s.window_before_min),
        end=reported_at + timedelta(minutes=s.window_after_min),
    )


def widen(w: TimeWindow, s: Settings) -> TimeWindow:
    pad = timedelta(minutes=s.window_widen_min)
    start, end = w.start - pad, w.end + pad
    limit = timedelta(hours=s.window_max_hours)
    if end - start > limit:  # keep within the tool limit, centred on the original window
        excess = (end - start - limit) / 2
        start, end = start + excess, end - excess
    return TimeWindow(start=start, end=end)


def build_incident(row: dict, s: Settings) -> IncidentInput:
    """Build IncidentInput from an app.incidents row (text there is already masked)."""
    return IncidentInput(
        incident_id=row["incident_id"],
        title=row["title"],
        symptom=row["symptom"],
        severity=Severity(row["severity"]),
        reported_at=row["reported_at"],
        affected_services=[ServiceId(x) for x in row.get("affected_services") or []],
        window=analysis_window(row["reported_at"], s),
    )
