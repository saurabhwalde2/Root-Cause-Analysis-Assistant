"""Intake: turn a stored or submitted incident into the agents' IncidentInput.

The analysis window comes from the structured `reported_at`, never from times written in the
ticket text (which may use any time zone).
"""

from datetime import datetime, timedelta

from rca.config import Settings
from rca.schemas.incident import IncidentInput, TimeWindow
from rca.taxonomy import ServiceId, Severity


def analysis_window(reported_at: datetime, settings: Settings) -> TimeWindow:
    """The window around `reported_at` that the agents look at (from config)."""
    return TimeWindow(
        start=reported_at - timedelta(minutes=settings.window_before_min),
        end=reported_at + timedelta(minutes=settings.window_after_min),
    )


def widen(window: TimeWindow, settings: Settings) -> TimeWindow:
    """The window padded on both sides, kept within the tools' maximum span."""
    padding = timedelta(minutes=settings.window_widen_min)
    start, end = window.start - padding, window.end + padding
    limit = timedelta(hours=settings.window_max_hours)
    if end - start > limit:  # keep within the tool limit, centred on the original window
        excess = (end - start - limit) / 2
        start, end = start + excess, end - excess
    return TimeWindow(start=start, end=end)


def build_incident(row: dict, settings: Settings) -> IncidentInput:
    """Build IncidentInput from an app.incidents row (text there is already masked)."""
    return IncidentInput(
        incident_id=row["incident_id"],
        title=row["title"],
        symptom=row["symptom"],
        severity=Severity(row["severity"]),
        reported_at=row["reported_at"],
        affected_services=[ServiceId(name) for name in row.get("affected_services") or []],
        window=analysis_window(row["reported_at"], settings),
    )
