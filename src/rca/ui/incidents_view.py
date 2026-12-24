"""The Incidents page: create an incident, with logs if there are any, or find an earlier one.

One incident is read and worked on elsewhere, on the Investigate page.
"""

import math
import re
from collections.abc import Callable
from datetime import datetime

import httpx
import streamlit as st

from rca.ui import team_view
from rca.ui.api_client import api, error_message
from rca.ui.paste_view import SERVICES, drop_waiting, keep_for, log_fields, waiting_for
from rca.ui.paste_view import render as render_logs
from rca.ui.style import SEVERITY_COLOURS, STATUS_COLOURS
from rca.ui.text import (
    INCIDENT_STATUS_LABELS,
    SEVERITY_NAMES,
    ZONE,
    ZONE_LABEL,
    label_safe,
    plural,
    severity_name,
    short_time,
    system_name,
)

MINE_KEY = "only_assigned_to_me"
CREATING_KEY = "creating_incident"  # the form is open
LOGS_KEY = "logs_for"  # the incident whose logs are being added, instead of the list
ROWS = 15
COLUMNS = [6, 4, 4, 3, 6]  # title, severity, status, person, what can be done
INCIDENT_NUMBER = re.compile(r"^INC-\d{4,6}$")  # as the API checks it (schemas/records.py)


def render(user: dict, open_incident: Callable[[str], None]) -> None:
    """The step for logs if one is open, else the form for a new incident or the list.

    `open_incident` is called with an incident to read on the Investigate page.
    """
    if st.session_state.get(LOGS_KEY):
        _logs_step(st.session_state[LOGS_KEY], open_incident)
        return
    if st.session_state.get(CREATING_KEY, False):
        st.title("Create an incident", anchor=False)
        _new_incident_form(open_incident)
        return
    title, create = st.columns([2, 1], vertical_alignment="center")
    title.title("Incidents", anchor=False)
    if create.button("Create incident", type="primary", icon=":material/add:", width="stretch"):
        st.session_state[CREATING_KEY] = True
        st.rerun()
    _unsaved_logs()
    _list(user, open_incident)


def _unsaved_logs() -> None:
    """A way back to logs given with a new incident, if the person left before saving them."""
    incident_id = waiting_for()
    if incident_id is None:
        return
    with st.container(border=True):
        st.text(f"The logs you gave with {incident_id} are not saved yet.")
        buttons = st.container(horizontal=True)
        if buttons.button("Check and save"):
            _show_logs_step(incident_id)
        buttons.button("Drop them", on_click=drop_waiting)


def _logs_step(incident_id: str, open_incident: Callable[[str], None]) -> None:
    """Check and save logs for a new or an earlier incident, then open it."""
    if st.button(
        "All incidents",
        type="tertiary",
        icon=":material/arrow_back:",
        help="Go back without saving logs.",
    ):
        _show_logs_step(None)
    response = api("GET", f"/incidents/{incident_id}")
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the incident."))
        return
    incident = response.json()
    title, skip = st.columns([2, 1], vertical_alignment="bottom")
    title.title(f"Logs for {incident_id}", anchor=False)
    if skip.button("Open incident", help="Go on without adding logs.", width="stretch"):
        st.session_state.pop(LOGS_KEY)
        open_incident(incident_id)
    st.text(incident["title"])
    st.caption(f"Reported {short_time(incident['reported_at'])}")

    def saved() -> None:
        """Leave this step, so the list is here the next time."""
        st.session_state.pop(LOGS_KEY)
        open_incident(incident_id)

    with st.container(border=True):
        render_logs(incident, saved)


def add_logs_to(incident_id: str) -> None:
    """Show the step for this incident's logs the next time the Incidents page is drawn."""
    st.session_state[LOGS_KEY] = incident_id


def _show_logs_step(incident_id: str | None) -> None:
    """Open the step for this incident, or go back to the list, and draw the page again."""
    st.session_state[LOGS_KEY] = incident_id
    st.rerun()


# ------------------------------------------------------------------ the list
def _list(user: dict, open_incident: Callable[[str], None]) -> None:
    """The incidents this person may see, newest first, with search and a filter."""
    search_box, mine_box = st.columns([2, 1], vertical_alignment="bottom")
    search = search_box.text_input(
        "Search by number or title", key="incident-search", persist_state="session"
    )
    mine = mine_box.toggle("Only assigned to me", key=MINE_KEY, persist_state="session")
    response, incidents = newest_incidents(mine)
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the list of incidents."))
        return
    if not incidents:
        st.info(
            "No incidents are assigned to you."
            if mine
            else "There are no incidents for you yet. Create one above, or ask a lead to assign "
            "you one."
        )
        return
    wanted = search.strip().casefold()
    found = [
        item for item in incidents if wanted in f"{item['incident_id']} {item['title']}".casefold()
    ]
    if not found:
        st.caption("No incident matches your search.")
        return
    pages = math.ceil(len(found) / ROWS)
    # The page buttons are under the list, so their value is read before they are drawn.
    page_key = f"incidents-page-{mine}-{wanted}"
    page = st.session_state.get(page_key) or 1
    if page > pages:  # the list got shorter meanwhile
        page = st.session_state[page_key] = pages
    st.caption(f"{plural(len(found), 'incident')}, newest first")
    with st.container(gap=None):
        with st.container(key="incident-columns"):
            names = ("Incident", "Severity", "Status", "Assigned to", "")
            for box, name in zip(st.columns(COLUMNS), names, strict=True):
                box.caption(name)
        for item in found[(page - 1) * ROWS : page * ROWS]:
            _row(item, user, open_incident)
    if pages > 1:
        st.pagination(pages, key=page_key)
    total = response.headers.get("x-total-count", "")
    if total.isdigit() and int(total) > len(incidents):
        st.caption(
            f"Only the newest {len(incidents)} of {total} incidents are searched. "
            "Open older ones from the list on the Dashboard."
        )


def _row(item: dict, user: dict, open_incident: Callable[[str], None]) -> None:
    """One line of the list: the title or the button opens the incident."""
    incident_id, owner = item["incident_id"], item.get("assigned_to")
    mine = owner == user["username"]
    with st.container(key=f"incident-row-{incident_id}"):
        about, severity, status, person, actions = st.columns(COLUMNS, vertical_alignment="center")
        with about.container(gap=None):
            if st.button(label_safe(item["title"]), type="tertiary", key=f"row-open-{incident_id}"):
                open_incident(incident_id)
            st.caption(f"{incident_id} · {short_time(item['reported_at'])}")
        severity.badge(
            severity_name(item["severity"]), color=SEVERITY_COLOURS.get(item["severity"])
        )
        status.badge(INCIDENT_STATUS_LABELS[item["status"]], color=STATUS_COLOURS[item["status"]])
        person.caption("You" if mine else label_safe(owner or "Nobody"))
        with actions.container(horizontal=True, horizontal_alignment="right", gap="small"):
            if not mine and st.button("Assign to me", key=f"row-mine-{incident_id}"):
                team_view.assign(incident_id, user["username"])
            if st.button("Investigate", key=f"row-investigate-{incident_id}"):
                open_incident(incident_id)


def newest_incidents(mine: bool = False) -> tuple[httpx.Response | None, list[dict]]:
    """The API's last answer and, if it was a success, a page of incidents, newest first.

    `mine` keeps only those assigned to the signed-in person.
    """
    params = {"assigned_to_me": mine, "newest_first": True}
    response = api("GET", "/incidents", params=params)
    if response is None or response.status_code != 200:
        return response, []
    return response, response.json()


# ------------------------------------------------------------------ a new incident
def incident_number(typed: str) -> str:
    """The incident number as stored: "5001" and "inc-5001" both mean INC-5001."""
    number = typed.strip().upper()
    return f"INC-{number}" if number.isdigit() else number


def form_problems(body: dict) -> list[str]:
    """What is missing or wrong in a new incident, in the form's own words."""
    problems = []
    if not INCIDENT_NUMBER.match(body["incident_id"]):
        problems.append("Incident number: use 4 to 6 digits, for example INC-5001.")
    if len(body["title"]) < 3:
        problems.append("Short title: write at least 3 characters.")
    if len(body["symptom"]) < 3:
        problems.append("What are users seeing: write at least 3 characters.")
    return problems


def _new_incident_form(open_incident: Callable[[str], None]) -> None:
    """A form for a ticket that is not in the list yet; a refused one keeps what was typed."""
    # A saved incident starts a fresh form: new keys, so Streamlit forgets the old values.
    form = st.session_state.setdefault("new_form", 0)
    now = datetime.now(ZONE)
    with st.form(f"new-incident-{form}", enter_to_submit=False):
        left, right = st.columns([1, 2])
        number = left.text_input(
            "Incident number",
            placeholder="INC-5001",
            help="4 to 6 digits, with or without INC- in front.",
            key=f"new-number-{form}",
        )
        title = right.text_input(
            "Short title",
            placeholder="VPN will not connect for remote staff",
            max_chars=200,
            key=f"new-title-{form}",
        )
        symptom = st.text_area("What are users seeing?", max_chars=2000, key=f"new-symptom-{form}")
        first, second, third = st.columns(3)
        severity = first.selectbox(
            "Severity",
            list(SEVERITY_NAMES),
            index=1,
            format_func=severity_name,
            key=f"new-severity-{form}",
        )
        day = second.date_input(
            "Date reported", value=now.date(), format="DD/MM/YYYY", key=f"new-day-{form}"
        )
        clock = third.time_input(
            f"Time reported ({ZONE_LABEL})",
            value=now.time().replace(second=0, microsecond=0),
            step=60,
            help="The assistant reads the logs from 30 minutes before to 10 minutes after.",
            key=f"new-time-{form}",
        )
        affected = st.multiselect(
            "Affected systems (if known)",
            SERVICES,
            format_func=system_name,
            key=f"new-affected-{form}",
        )
        with st.expander("Add logs (optional)"):
            st.caption(
                "Made-up logs only. You see how they were read, with private details hidden, "
                "before they are saved."
            )
            logs = log_fields(f"new-{form}")
        with st.container(horizontal=True):
            submitted = st.form_submit_button("Create incident", type="primary")
            cancelled = st.form_submit_button("Cancel")
    if cancelled:
        _close_form()
        st.rerun()
    if not submitted:
        return
    body = {
        "incident_id": incident_number(number),
        "title": title.strip(),
        "symptom": symptom.strip(),
        "severity": severity,
        "reported_at": datetime.combine(day, clock, tzinfo=ZONE).isoformat(),
        "affected_services": affected,
    }
    problems = form_problems(body)
    if logs is not None and logs["both"]:
        problems.append("Logs: paste text or choose a file, not both.")
    if problems:
        st.error("\n\n".join(problems))
        return
    response = api("POST", "/incidents", json=body)
    if response is None or response.status_code != 201:
        st.error(error_message(response, "Could not create the incident."))
        return
    incident_id = body["incident_id"]
    _close_form()
    st.session_state[team_view.SAVED_KEY] = f"Created {incident_id}"
    if logs is None:
        open_incident(incident_id)
    keep_for(incident_id, logs)
    _show_logs_step(incident_id)


def _close_form() -> None:
    """Close the form and forget what was typed."""
    st.session_state[CREATING_KEY] = False
    st.session_state["new_form"] += 1
