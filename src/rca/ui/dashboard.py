"""The dashboard: incidents by severity level and by resolved, in progress or unresolved.

Figures come from the API (GET /dashboard). Resolved, in progress and unresolved are the
incident status engineers set on the Investigate page; the diagnosis row underneath says how
far the assistant's analysis got. Incident titles come from tickets, so they are shown only in
tables, never as Markdown.
"""

import math
from collections.abc import Callable
from datetime import UTC, datetime

import streamlit as st

from rca.ui.api_client import api, error_message
from rca.ui.text import ZONE_LABEL, category_name, confidence_level, local_time, severity_name

# Diagnosis status, worked out from the latest analysis and its review.
STATUS_LABELS = {
    "not_analysed": "Not analysed yet",
    "active": "Being analysed",
    "awaiting_review": "Report needs checking",
    "resolved": "Report accepted",
    "rejected": "Report marked not useful",
    "failed": "Analysis did not finish",
}
DIAGNOSIS_HELP = {
    "not_analysed": "Nobody has pressed Analyze incident for these yet.",
    "active": "The assistant is reading the logs right now.",
    "awaiting_review": "The assistant wrote a report, and a person needs to check it.",
    "resolved": "A person said the report is right or corrected it, or the assistant was sure "
    "enough that no check was needed. This is about the report, not about the problem being "
    "fixed.",
    "rejected": "A person said the report was wrong or did not help.",
    "failed": "The analysis stopped with an error. Try Analyze incident again.",
}
RESOLUTION_LABELS = {
    "resolved": "Fixed",
    "in_progress": "Being worked on",
    "unresolved": "Not fixed yet",
}
LEVEL_LABELS = {
    "critical": "Critical",
    "high": "High",
    "medium": "Medium",
    "low": "Low",
    "unknown": "Unknown",
}
LEVEL_SEVERITY = {"critical": "SEV1", "high": "SEV2", "medium": "SEV3", "low": "SEV4"}
STATUS_HELP = {
    "in_progress": "Someone said they are working on it (also called in progress).",
    "unresolved": "Nobody has started on it yet, or it broke again (also called open).",
    "resolved": "Someone checked that everything works again and marked it as fixed "
    "(also called resolved).",
}
# Severity uses the status ramp (worst is red); the resolution split uses its own three
# hues so "unresolved" never reads as "critical" on the same page.
LEVEL_COLORS = {
    "critical": "#dc3c3d",
    "high": "#f18a59",
    "medium": "#f2a600",
    "low": "#8a8a8a",
    "unknown": "#6a4ce2",
}
RESOLUTION_COLORS = {"resolved": "#0aac23", "in_progress": "#257de0", "unresolved": "#f47230"}
BUCKETS = {"hour": "Hour", "day": "Day"}
REFRESH_SECONDS = 10
PAGE_SIZE = 500  # the most incidents one GET /dashboard returns
PAGE_KEY = "dashboard_page"


def render(open_incident: Callable[[str], None] | None = None) -> None:
    """Draw the dashboard controls, then the figures (refreshed on a timer if asked).

    `open_incident` is called with the ID of an incident picked in the list.
    """
    title, bucket_box, live_box = st.columns([5, 3, 3], vertical_alignment="bottom")
    title.title("Dashboard", anchor=False)
    bucket = bucket_box.segmented_control(
        "Show the charts by",
        list(BUCKETS),
        default="day",
        format_func=BUCKETS.get,
        key="dashboard_bucket",
    )
    live = live_box.toggle(
        "Auto-refresh",
        value=True,
        key="dashboard_live",
        help=f"Refresh the numbers by themselves every {REFRESH_SECONDS} seconds.",
    )
    # The control returns None when the selected segment is clicked again.
    bucket = bucket or "day"
    st.fragment(_figures, run_every=REFRESH_SECONDS if live else None)(bucket, open_incident)


def _figures(bucket: str, open_incident: Callable[[str], None] | None = None) -> None:
    """Fetch the dashboard and draw tiles, charts and tables, or an error."""
    page = st.session_state.get(PAGE_KEY, 1)
    params = {
        "bucket": bucket,
        "limit": PAGE_SIZE,
        "offset": (page - 1) * PAGE_SIZE,
        "newest_first": True,
    }
    response = api("GET", "/dashboard", params=params)
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the dashboard."))
        return
    body = response.json()
    if not body["total"]:
        st.info("There are no incidents for you yet. Add one on the left, under Investigate.")
        return
    _resolution_tiles(body)
    _level_tiles(body["by_level"])
    _diagnosis_tiles(body["counts"])
    st.caption(
        "Fixed, being worked on and not fixed yet are set by people on the Investigate page. "
        "The row about the assistant's reports counts each incident once, by its latest "
        f"analysis; test runs are left out. Updated {local_time(datetime.now(UTC).isoformat())}."
    )
    bar_box, backlog_box = st.columns(2)
    with bar_box:
        _resolution_by_level(body["by_level"])
    with backlog_box:
        _backlog_trend(body["trend"], bucket)
    _volume_trend(body["trend"], body["by_level"], bucket)
    list_tab, severity_tab = st.tabs(["List of incidents", "Numbers by severity"])
    with severity_tab:
        _by_severity(body["by_level"], body["by_severity"])
    with list_tab:
        _page_choice(body["total"])
        _incident_table(body["incidents"], body["review_threshold"], open_incident)


def _page_choice(total: int) -> None:
    """Which page of the incident list to show, if there is more than one."""
    pages = math.ceil(total / PAGE_SIZE)
    if pages > 1:
        st.selectbox(
            f"Page (of {pages}, newest incidents first)", range(1, pages + 1), key=PAGE_KEY
        )
        st.caption("The choices below search this page only.")


def _resolution_tiles(body: dict) -> None:
    """Total, resolved, in progress and unresolved, side by side."""
    resolutions = body["resolutions"]
    total, resolved, in_progress, unresolved = st.columns(4)
    total.metric("All incidents", body["total"], border=True)
    for box, key in (
        (resolved, "resolved"),
        (in_progress, "in_progress"),
        (unresolved, "unresolved"),
    ):
        box.metric(RESOLUTION_LABELS[key], resolutions[key], help=STATUS_HELP[key], border=True)


def _diagnosis_tiles(counts: dict[str, int]) -> None:
    """How far the assistant's analysis got, one small tile per diagnosis status."""
    st.caption("The assistant's reports")
    for box, (key, label) in zip(
        [*st.columns(3), *st.columns(3)], STATUS_LABELS.items(), strict=True
    ):
        box.metric(label, counts.get(key, 0), help=DIAGNOSIS_HELP[key])


def _level_tiles(by_level: dict[str, dict[str, int]]) -> None:
    """One tile per severity level: how many, and how many are still open."""
    levels = [level for level in by_level if level != "unknown" or sum(by_level[level].values())]
    for box, level in zip(st.columns(len(levels)), levels, strict=True):
        counts = by_level[level]
        still_open = counts["in_progress"] + counts["unresolved"]
        severity = LEVEL_SEVERITY.get(level)
        box.metric(
            f"{LEVEL_LABELS[level]} ({severity})" if severity else LEVEL_LABELS[level],
            sum(counts.values()),
            delta=f"{still_open} not fixed",
            # Red when anything is open, grey when everything at this level is resolved.
            delta_color="inverse" if still_open else "off",
            delta_arrow="off",
            border=True,
        )


def _resolution_by_level(by_level: dict[str, dict[str, int]]) -> None:
    """Stacked bars: resolved, in progress and unresolved for each severity level."""
    st.markdown("**Fixed and not fixed, by severity**")
    levels = [level for level in by_level if level != "unknown" or sum(by_level[level].values())]
    # "Order" stacks resolved at the bottom, then in progress, then unresolved.
    values = [
        {
            "Severity": LEVEL_LABELS[level],
            "Resolution": label,
            "Incidents": by_level[level][key],
            "Order": order,
        }
        for level in levels
        for order, (key, label) in enumerate(RESOLUTION_LABELS.items())
    ]
    st.vega_lite_chart(
        {
            "data": {"values": values},
            "height": 320,
            "mark": {"type": "bar", "cornerRadiusEnd": 4, "stroke": "white", "strokeWidth": 2},
            "encoding": {
                "x": {
                    "field": "Severity",
                    "type": "nominal",
                    "sort": [LEVEL_LABELS[level] for level in levels],
                    "axis": {"title": None, "labelAngle": 0},
                },
                "y": {
                    "field": "Incidents",
                    "type": "quantitative",
                    "stack": "zero",
                    "axis": {"tickMinStep": 1},
                },
                "color": _color_scale("Resolution", RESOLUTION_LABELS, RESOLUTION_COLORS),
                "order": {"field": "Order", "type": "quantitative"},
                "tooltip": [
                    {"field": "Severity"},
                    {"field": "Resolution", "title": "Status"},
                    {"field": "Incidents", "type": "quantitative"},
                ],
            },
        },
        width="stretch",
    )


def _backlog_trend(points: list[dict], bucket: str) -> None:
    """Lines: reported and resolved per period, and the open backlog at each period's end."""
    st.markdown("**New, fixed and still open over time**")
    series = {"reported": "New", "resolved": "Fixed", "open": "Still open"}
    colors = {
        "reported": "#257de0",
        "resolved": RESOLUTION_COLORS["resolved"],
        "open": RESOLUTION_COLORS["unresolved"],
    }
    _line_chart(points, series, colors, bucket, "Incidents", height=320)


def _volume_trend(points: list[dict], by_level: dict[str, dict[str, int]], bucket: str) -> None:
    """Lines: incidents reported per period, one line per severity level present."""
    st.markdown("**New incidents, by severity**")
    # Levels with no incidents add only a flat line at zero, so they are left out.
    series = {
        level: LEVEL_LABELS[level] for level, counts in by_level.items() if sum(counts.values())
    }
    _line_chart(points, series, LEVEL_COLORS, bucket, "New incidents", height=300)


def _line_chart(
    points: list[dict],
    series: dict[str, str],
    colors: dict[str, str],
    bucket: str,
    y_title: str,
    height: int,
) -> None:
    """One line per `series` key over the trend periods, with a hover tooltip per point."""
    if not points:
        st.caption("Nothing to plot yet.")
        return
    values = [
        {"Period": _wall_clock(point["period"]), "Series": label, "Incidents": point.get(key, 0)}
        for point in points
        for key, label in series.items()
    ]
    time_format = "%d %b %H:%M" if bucket == "hour" else "%d %b"
    st.vega_lite_chart(
        {
            "data": {"values": values},
            "height": height,
            # Points show the value on hover; they are small, so a long hourly series stays a line.
            "mark": {"type": "line", "strokeWidth": 2, "point": {"size": 30}},
            "encoding": {
                "x": {
                    "field": "Period",
                    "type": "temporal",
                    "title": f"{BUCKETS[bucket]} ({ZONE_LABEL})",
                    # One tick per period at most, so a short daily series does not repeat dates.
                    "axis": {"format": time_format, "tickCount": {"interval": bucket}},
                },
                "y": {
                    "field": "Incidents",
                    "type": "quantitative",
                    "title": y_title,
                    "axis": {"tickMinStep": 1},
                },
                "color": _color_scale("Series", series, colors),
                "tooltip": [
                    {"field": "Period", "type": "temporal", "format": time_format},
                    {"field": "Series", "title": "Line"},
                    {"field": "Incidents", "type": "quantitative"},
                ],
            },
        },
        width="stretch",
    )


def _color_scale(field: str, labels: dict[str, str], colors: dict[str, str]) -> dict:
    """A fixed label-to-colour mapping, so a colour always means the same thing."""
    return {
        "field": field,
        "type": "nominal",
        "scale": {
            "domain": list(labels.values()),
            "range": [colors[key] for key in labels],
        },
        "legend": {"orient": "bottom", "title": None},
    }


def _wall_clock(period: str) -> str:
    """A period start as wall-clock time with no offset.

    Without the offset the chart shows the time as the API counted it, instead of converting
    it to the browser's time zone.
    """
    return datetime.fromisoformat(period).replace(tzinfo=None).isoformat()


def _by_severity(by_level: dict[str, dict[str, int]], by_severity: dict[str, dict]) -> None:
    """The figures behind the charts: one row per severity level, by resolution and status."""
    rows = []
    for level, counts in by_level.items():
        if level == "unknown" and not sum(counts.values()):
            continue
        severity = LEVEL_SEVERITY.get(level, "")
        statuses = by_severity.get(severity, {})
        rows.append(
            {"Severity": severity_name(severity) if severity else LEVEL_LABELS[level]}
            | {RESOLUTION_LABELS[key]: n for key, n in counts.items()}
            | {STATUS_LABELS[key]: n for key, n in statuses.items() if key != "resolved"}
            | {"Total": sum(counts.values())}
        )
    st.dataframe(rows, hide_index=True, width="stretch")


def picked_incident(rows: list[dict], selected: list[int]) -> str | None:
    """The incident of the selected row, or None (also if a refresh made the list shorter)."""
    return rows[selected[0]]["Incident"] if selected and selected[0] < len(rows) else None


def _incident_table(
    incidents: list[dict],
    review_threshold: float,
    open_incident: Callable[[str], None] | None = None,
) -> None:
    """These incidents with severity and status; empty filters show all, a row opens it."""
    level_box, resolution_box, status_box = st.columns(3)
    levels = level_box.multiselect(
        "Severity",
        list(LEVEL_LABELS),
        placeholder="All",
        format_func=LEVEL_LABELS.get,
    )
    resolutions = resolution_box.multiselect(
        "Fixed?",
        list(RESOLUTION_LABELS),
        placeholder="All",
        format_func=RESOLUTION_LABELS.get,
    )
    statuses = status_box.multiselect(
        "Assistant's report",
        list(STATUS_LABELS),
        placeholder="All",
        format_func=STATUS_LABELS.get,
    )
    rows = [
        {
            "Incident": item["incident_id"],
            "Severity": severity_name(item["severity"]),
            "Fixed?": RESOLUTION_LABELS[item["resolution"]],
            "Assistant's report": STATUS_LABELS[item["status"]],
            "Assigned to": item.get("assigned_to") or "",
            "Title": item["title"],
            "Reported on": local_time(item["reported_at"]),
            "Fixed on": local_time(item["resolved_at"]),
            "Cause": category_name(item["root_cause_category"])
            if item["root_cause_category"]
            else "",
            "Where it started": item["origin_service"] or "",
            "How sure": confidence_level(item["confidence"], review_threshold)
            if item["confidence"] is not None
            else "",
            "Last analysed": local_time(item["last_run_at"]),
        }
        for item in incidents
        if (not levels or item["severity_level"] in levels)
        and (not resolutions or item["resolution"] in resolutions)
        and (not statuses or item["status"] in statuses)
    ]
    if not rows:
        st.caption("No incidents match what you picked above.")
        return
    st.caption("Tick the box at the start of a row to open that incident.")
    table = st.dataframe(
        rows,
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
    )
    picked = picked_incident(rows, table.selection.rows)
    if picked and open_incident:
        open_incident(picked)
