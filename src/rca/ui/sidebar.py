"""The sidebar: is the system up, how much model quota is left, which incident, a new one."""

import re
from datetime import datetime

import httpx
import streamlit as st

from rca.taxonomy import active_services
from rca.ui.api_client import api, error_message
from rca.ui.text import (
    SEVERITY_NAMES,
    ZONE,
    ZONE_LABEL,
    label_safe,
    local_time,
    severity_name,
)

SERVICES = [service.value for service in active_services()]
PICK_KEY = "incident_pick"
OPEN_KEY = "open_incident"  # an incident to choose the next time the picker is drawn
ADDED_KEY = "incident_added"
MINE_KEY = "only_assigned_to_me"
INCIDENT_NUMBER = re.compile(r"^INC-\d{4,6}$")  # as the API checks it (schemas/records.py)


def render() -> dict | None:
    """Draw the incident picker and return the chosen incident (None if there is none)."""
    if not api_ready():
        return None
    mine = st.session_state.get(MINE_KEY, False)
    response, incidents = newest_incidents(mine)
    if response is None or response.status_code != 200:
        st.sidebar.error(error_message(response, "Could not load the list of incidents."))
        return None
    if incidents or mine:
        st.sidebar.toggle(
            "Only assigned to me",
            key=MINE_KEY,
            on_change=_filter_changed,
            persist_state="session",
        )
    if not incidents:
        st.sidebar.info(
            "No incidents are assigned to you."
            if mine
            else "There are no incidents for you yet. Add one below, or ask a lead to assign "
            "you one."
        )
        with st.sidebar.expander("Add an incident"):
            _new_incident_form()
        return None
    by_id = {item["incident_id"]: item for item in incidents}
    _preselect(by_id)
    chosen_id = st.sidebar.selectbox(
        "Incident",
        list(by_id),
        format_func=lambda key: (
            f"{key} · {severity_name(by_id[key]['severity'])} · {by_id[key]['title']}"
            if key in by_id
            else key
        ),
        help="Newest first. Type to search by number or title.",
        key=PICK_KEY,
        persist_state="session",  # keeps the choice while another page is open
    )
    chosen = by_id[chosen_id]
    st.query_params["incident"] = chosen_id  # so the address can be shared
    # The picker cuts long titles off; the full one goes underneath.
    st.sidebar.caption(label_safe(chosen["title"]))
    total = response.headers.get("x-total-count", "")
    if total.isdigit() and int(total) > len(incidents):
        st.sidebar.caption(
            f"Showing the newest {len(incidents)} of {total} incidents. "
            "Open older ones from the list on the Dashboard."
        )
    with st.sidebar.expander("Add an incident"):
        _new_incident_form()
    added = st.session_state.pop(ADDED_KEY, None)
    if added:
        st.toast(f"Added {added}")
    return chosen


def open_next(incident_id: str) -> None:
    """Choose this incident the next time the Investigate page is drawn."""
    st.session_state[OPEN_KEY] = incident_id


def _filter_changed() -> None:
    """Start from the newest assigned incident when the filter is turned on."""
    if st.session_state[MINE_KEY]:
        st.session_state.pop(PICK_KEY, None)
        st.query_params.pop("incident", None)


def _preselect(by_id: dict[str, dict]) -> None:
    """Choose the incident another page asked for, the one already open, or the address's one.

    Side effect: adds it to `by_id` if it is older than the incidents listed there.
    """
    wanted = (
        st.session_state.pop(OPEN_KEY, None)
        or st.session_state.get(PICK_KEY)
        or st.query_params.get("incident")
    )
    if wanted and wanted not in by_id and INCIDENT_NUMBER.match(wanted):
        response = api("GET", f"/incidents/{wanted}")
        if response is not None and response.status_code == 200:
            by_id[wanted] = response.json()
    # Always set, so the browser's box shows the incident that is open, not the last one chosen.
    st.session_state[PICK_KEY] = wanted if wanted in by_id else next(iter(by_id))
    if wanted and wanted not in by_id:
        st.warning(f"{label_safe(wanted[:40])} was not found, so the newest incident is shown.")


def newest_incidents(mine: bool = False) -> tuple[httpx.Response | None, list[dict]]:
    """The API's last answer and, if it was a success, a page of incidents, newest first.

    `mine` keeps only those assigned to the signed-in person.
    """
    params = {"assigned_to_me": mine}
    response = api("GET", "/incidents", params=params)
    if response is None or response.status_code != 200:
        return response, []
    incidents = response.json()
    total = response.headers.get("x-total-count", "")
    if total.isdigit() and int(total) > len(incidents):
        # The API lists the oldest first, so the newest are at the end.
        response = api("GET", "/incidents", params=params | {"offset": int(total) - len(incidents)})
        if response is None or response.status_code != 200:
            return response, []
        incidents = response.json()
    return response, incidents[::-1]


def api_ready() -> bool:
    """API, database and model status; False when nothing else can work."""
    response = api("GET", "/health")
    if response is None:
        st.sidebar.error(
            "The app's server is not answering. Reload this page in a minute; if it still does "
            "not answer, tell whoever runs the app."
        )
        return False
    health = response.json()
    if not health.get("db"):
        st.sidebar.error("The database is not answering. Reload this page in a minute.")
        return False
    if health.get("status") != "ok":
        st.sidebar.error(
            "Another copy of the app is using this database, so this one has stopped. Tell "
            "whoever runs the app to stop one of them."
        )
        return False
    if not health.get("llm"):
        st.sidebar.caption(
            "AI model off: reports are still made, from the logs and known problems only."
        )
        return True
    quota = api("GET", "/quota")
    if quota is not None and quota.status_code == 200:
        body = quota.json()
        left = min(body["left"].values()) if body["left"] else 0
        st.sidebar.caption(
            f"AI model on: {left} AI requests left today (one analysis uses up to 5). "
            f"The count resets on {local_time(body['resets_at'])}."
        )
        if left == 0:
            st.sidebar.warning(
                "Today's AI allowance is used up. Reports are still made, from the logs and "
                "known problems only."
            )
    return True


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


def _new_incident_form() -> None:
    """A form for a ticket that is not in the list yet; a refused one keeps what was typed."""
    # A saved incident starts a fresh form: new keys, so Streamlit forgets the old values.
    form = st.session_state.setdefault("new_form", 0)
    now = datetime.now(ZONE)
    with st.form(f"new-incident-{form}", enter_to_submit=False):
        number = st.text_input(
            "Incident number",
            placeholder="INC-5001",
            help="4 to 6 digits, with or without INC- in front.",
            key=f"new-number-{form}",
        )
        title = st.text_input(
            "Short title",
            placeholder="VPN will not connect for remote staff",
            max_chars=200,
            key=f"new-title-{form}",
        )
        symptom = st.text_area("What are users seeing?", max_chars=2000, key=f"new-symptom-{form}")
        severity = st.selectbox(
            "Severity",
            list(SEVERITY_NAMES),
            index=1,
            format_func=severity_name,
            key=f"new-severity-{form}",
        )
        day = st.date_input(
            "Date reported", value=now.date(), format="DD/MM/YYYY", key=f"new-day-{form}"
        )
        clock = st.time_input(
            f"Time reported ({ZONE_LABEL})",
            value=now.time().replace(second=0, microsecond=0),
            step=60,
            help="The assistant reads the logs from 30 minutes before to 10 minutes after.",
            key=f"new-time-{form}",
        )
        affected = st.multiselect(
            "Affected systems (if known)", SERVICES, key=f"new-affected-{form}"
        )
        submitted = st.form_submit_button("Add incident")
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
    if problems:
        st.error("\n\n".join(problems))
        return
    response = api("POST", "/incidents", json=body)
    if response is None or response.status_code != 201:
        st.error(error_message(response, "Could not add the incident."))
        return
    st.session_state["new_form"] = form + 1
    st.session_state[ADDED_KEY] = body["incident_id"]
    open_next(body["incident_id"])
    st.rerun()
