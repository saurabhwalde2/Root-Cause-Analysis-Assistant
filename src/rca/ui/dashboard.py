"""The dashboard: what needs attention now, the incidents behind it, and how it changes over time.

Figures come from the API (GET /dashboard). Fixed, being worked on and not fixed yet are the
incident status engineers set on the Investigate page; the assistant's reports are counted by
how far the latest analysis got. Incident titles come from tickets, so they are shown only in
tables, never as Markdown.
"""

import math
from collections.abc import Callable
from datetime import UTC, datetime

import streamlit as st

from rca.ui.api_client import api, error_message
from rca.ui.style import LEVEL_COLORS, RESOLUTION_COLORS, TEAL
from rca.ui.text import (
    ZONE_LABEL,
    category_name,
    clock,
    confidence_level,
    severity_name,
    short_time,
    system_name,
)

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
BUCKETS = {"hour": "Hour", "day": "Day"}
REFRESH_SECONDS = 10
PAGE_SIZE = 500  # the most incidents one GET /dashboard returns
PAGE_KEY = "dashboard_page"
BUCKET_KEY = "dashboard_bucket"
SHOW_KEY = "dashboard_show"  # the figure pressed, which filters the list


def _is_open(item: dict) -> bool:
    """Whether the problem is not fixed yet."""
    return item["resolution"] != "resolved"


SHOWS: dict[str, tuple[str, Callable[[dict], bool]]] = {
    "open": ("Open", _is_open),
    "critical": (
        "Critical open",
        lambda item: _is_open(item) and item["severity_level"] == "critical",
    ),
    "review": ("Reports to check", lambda item: item["status"] == "awaiting_review"),
    "unassigned": ("Unassigned", lambda item: _is_open(item) and not item.get("assigned_to")),
    "fixed": ("Fixed", lambda item: not _is_open(item)),
}


def render(show_picked: Callable[[dict], None] | None = None) -> None:
    """Draw the title and the refresh switch, then the figures (refreshed on a timer if asked).

    `show_picked` is called with the incident ticked in the list, to draw what can be done with it.
    """
    with st.container(horizontal=True, vertical_alignment="center"):
        st.title("Dashboard", anchor=False, width="stretch")
        live = st.toggle(
            f"Refresh every {REFRESH_SECONDS} seconds", value=True, key="dashboard_live"
        )
    st.fragment(_figures, run_every=REFRESH_SECONDS if live else None)(show_picked)


def _figures(show_picked: Callable[[dict], None] | None = None) -> None:
    """Fetch the dashboard and draw the figures, the list and the charts, or an error."""
    # Both controls are drawn under what they change, so their values are read from the session.
    page = st.session_state.get(PAGE_KEY) or 1
    # The control holds None when the selected segment is clicked again.
    bucket = st.session_state.get(BUCKET_KEY) or "day"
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
        st.info("There are no incidents for you yet. Create one on the Incidents page.")
        return
    pages = math.ceil(body["total"] / PAGE_SIZE)
    if page > pages:  # incidents were removed meanwhile
        st.session_state[PAGE_KEY] = pages
        st.rerun()
    _tiles(body, pages)
    list_tab, severity_tab = st.tabs(["List of incidents", "Numbers by severity"])
    with severity_tab:
        _by_severity(body["by_level"], body["by_severity"])
    with list_tab:
        _incident_table(body["incidents"], body["review_threshold"], show_picked)
        if pages > 1:
            st.pagination(pages, key=PAGE_KEY)
            st.caption("Newest first. The choices above search this page only.")
    st.divider()
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("Over time", anchor=False, width="stretch")
        st.segmented_control(
            "Show the charts by",
            list(BUCKETS),
            default="day",
            format_func=BUCKETS.get,
            key=BUCKET_KEY,
            label_visibility="collapsed",
        )
    bar_box, backlog_box = st.columns(2)
    with bar_box:
        _resolution_by_level(body["by_level"])
    with backlog_box:
        _backlog_trend(body["trend"], bucket)
    _volume_trend(body["trend"], body["by_level"], bucket)


def _tiles(body: dict, pages: int) -> None:
    """What needs attention and what is fixed; pressing a figure shows only those in the list."""
    critical = body["by_level"].get("critical", {})
    unassigned = sum(map(SHOWS["unassigned"][1], body["incidents"]))
    figures = {
        "open": body["total"] - body["resolutions"]["resolved"],
        "critical": critical.get("unresolved", 0) + critical.get("in_progress", 0),
        "review": body["counts"].get("awaiting_review", 0),
        "unassigned": unassigned,
        "fixed": body["resolutions"]["resolved"],
    }
    shown = st.session_state.get(SHOW_KEY)
    with st.container(key="tiles"):
        for box, (key, (label, _)) in zip(st.columns(len(SHOWS)), SHOWS.items(), strict=True):
            # The API does not count these, so with more pages it is the count of this one.
            where = " on this page" if key == "unassigned" and pages > 1 else ""
            box.button(
                f"**{figures[key]:,}** {label}{where}",
                key=f"tile-{key}",
                type="primary" if shown == key else "secondary",
                on_click=_show,
                args=(key,),
                width="stretch",
            )
    st.caption(
        f"Press a number to see only those incidents, and again to see all {body['total']:,}. "
        f"Updated {clock(datetime.now(UTC).isoformat())}."
    )


def _show(key: str) -> None:
    """Filter the list by this figure, or show all again if it was on already."""
    st.session_state[SHOW_KEY] = None if st.session_state.get(SHOW_KEY) == key else key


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
        "reported": TEAL,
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
            | {"Total": sum(counts.values())}
            | {RESOLUTION_LABELS[key]: n for key, n in counts.items()}
            | {STATUS_LABELS[key]: n for key, n in statuses.items() if key != "resolved"}
        )
    helps = {RESOLUTION_LABELS[key]: words for key, words in STATUS_HELP.items()}
    helps |= {STATUS_LABELS[key]: words for key, words in DIAGNOSIS_HELP.items()}
    st.dataframe(
        rows,
        hide_index=True,
        width="stretch",
        column_config={name: st.column_config.Column(help=words) for name, words in helps.items()},
    )
    st.caption(
        "The columns up to “Not fixed yet” are what people set on the Investigate page. The others "
        "are about the assistant's reports, one per incident, by its latest analysis."
    )


def picked_incident(rows: list[dict], selected: list[int]) -> str | None:
    """The incident of the selected row, or None (also if a refresh made the list shorter)."""
    return rows[selected[0]]["Incident"] if selected and selected[0] < len(rows) else None


def _incident_table(
    incidents: list[dict],
    review_threshold: float,
    show_picked: Callable[[dict], None] | None = None,
) -> None:
    """These incidents with severity and status; no figure pressed and empty filters show all.

    `show_picked` draws what can be done with the incident of the ticked row, under the table.
    """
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
    shown = st.session_state.get(SHOW_KEY)
    rows = [
        {
            "Incident": item["incident_id"],
            "Title": item["title"],
            "Severity": severity_name(item["severity"]),
            "Fixed?": RESOLUTION_LABELS[item["resolution"]],
            "Assistant's report": STATUS_LABELS[item["status"]],
            "Assigned to": item.get("assigned_to") or "",
            f"Reported ({ZONE_LABEL})": short_time(item["reported_at"]),
            f"Fixed ({ZONE_LABEL})": short_time(item["resolved_at"]),
            "Cause": category_name(item["root_cause_category"])
            if item["root_cause_category"]
            else "",
            "Where it started": system_name(item["origin_service"] or ""),
            "How sure": confidence_level(item["confidence"], review_threshold)
            if item["confidence"] is not None
            else "",
            f"Analysed ({ZONE_LABEL})": short_time(item["last_run_at"]),
        }
        for item in incidents
        if (shown is None or SHOWS[shown][1](item))
        and (not levels or item["severity_level"] in levels)
        and (not resolutions or item["resolution"] in resolutions)
        and (not statuses or item["status"] in statuses)
    ]
    if not rows:
        st.caption("No incidents match what you picked above.")
        return
    st.caption("Tick the box at the start of a row to assign or open that incident.")
    # No key: when the rows change the tick is cleared, so it never moves to another incident.
    table = st.dataframe(
        rows,
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
    )
    picked = picked_incident(rows, table.selection.rows)
    if picked and show_picked:
        show_picked(next(item for item in incidents if item["incident_id"] == picked))
