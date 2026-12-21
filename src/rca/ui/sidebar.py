"""The sidebar: is the system up, how much model quota is left, which incident, a new one."""

import re
from datetime import datetime

import httpx
import streamlit as st

from rca.taxonomy import active_services
from rca.ui.api_client import api, error_message
from rca.ui.text import DEFAULT_USER, IST, SEVERITY_NAMES, label_safe, severity_name

SERVICES = [service.value for service in active_services()]
PICK_KEY = "incident_pick"
OPEN_KEY = "open_incident"  # an incident to choose the next time the picker is drawn
ADDED_KEY = "incident_added"
# The API accepts the same characters (schemas/api.py PersonName).
NAME_PATTERN = re.compile(r"^[A-Za-z0-9 ._-]{1,60}$")


INCIDENT_NUMBER = re.compile(r"^INC-\d{4,6}$")  # as the API checks it (schemas/records.py)


def name_box() -> None:
    """The box for the user's name, on every page so that Streamlit keeps what was typed."""
    name = st.sidebar.text_input(
        "Your name",
        key="user_name",
        max_chars=60,
        placeholder="Type your name",
        help="Your name is shown next to the answers and updates you save. It is not a login.",
    ).strip()
    if name and not NAME_PATTERN.match(name):
        st.sidebar.caption(
            "Please use only letters, numbers, spaces, dots, dashes or underscores. "
            f"Until then your updates are saved as {DEFAULT_USER}."
        )


def user_name() -> str:
    """The name typed in the sidebar, or DEFAULT_USER if it is empty or not allowed."""
    name = (st.session_state.get("user_name") or "").strip()
    return name if NAME_PATTERN.match(name) else DEFAULT_USER


def render() -> dict | None:
    """Draw the incident picker and return the chosen incident (None if there is none)."""
    if not api_ready():
        return None
    response, incidents = newest_incidents()
    if response is None or response.status_code != 200:
        st.sidebar.error(error_message(response, "Could not load the list of incidents."))
        return None
    if not incidents:
        st.sidebar.info("There are no incidents yet. Add one below.")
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
        st.sidebar.caption(f"Showing the newest {len(incidents)} of {total} incidents.")
    with st.sidebar.expander("Add an incident"):
        _new_incident_form()
    added = st.session_state.pop(ADDED_KEY, None)
    if added:
        st.toast(f"Added {added}")
    return chosen


def open_next(incident_id: str) -> None:
    """Choose this incident the next time the Investigate page is drawn."""
    st.session_state[OPEN_KEY] = incident_id


def _preselect(by_id: dict[str, dict]) -> None:
    """Choose the incident another page asked for, or on a first visit the one in the address."""
    wanted = st.session_state.pop(OPEN_KEY, None)
    if wanted is None and PICK_KEY not in st.session_state:
        wanted = st.query_params.get("incident")
    if wanted in by_id:
        st.session_state[PICK_KEY] = wanted
    elif wanted:
        st.warning(f"{label_safe(wanted[:40])} was not found, so the newest incident is shown.")


def newest_incidents() -> tuple[httpx.Response | None, list[dict]]:
    """The API's last answer and, if it was a success, a page of incidents, newest first."""
    response = api("GET", "/incidents")
    if response is None or response.status_code != 200:
        return response, []
    incidents = response.json()
    total = response.headers.get("x-total-count", "")
    if total.isdigit() and int(total) > len(incidents):
        # The API lists the oldest first, so the newest are at the end.
        response = api("GET", "/incidents", params={"offset": int(total) - len(incidents)})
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
            f"The count resets on {_reset_time(body['resets_at_ist'])}."
        )
        if left == 0:
            st.sidebar.warning(
                "Today's AI allowance is used up. Reports are still made, from the logs and "
                "known problems only."
            )
    return True


def _reset_time(text: str) -> str:
    """The quota reset ("2026-12-22 13:30 IST") written like every other time on the page."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M IST").strftime("%d %b %Y, %H:%M IST")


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
    now = datetime.now(IST)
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
            "Time reported (IST)",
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
        "reported_at": datetime.combine(day, clock, tzinfo=IST).isoformat(),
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
