"""The sidebar: is the system up, how much model quota is left, which incident, a new one."""

from datetime import UTC, datetime

import streamlit as st

from rca.taxonomy import ServiceId
from rca.ui.api_client import API, api, error_message
from rca.ui.text import ist

SEVERITIES = ["SEV1", "SEV2", "SEV3", "SEV4"]
SERVICES = [service.value for service in ServiceId]


def render() -> dict | None:
    """Draw the sidebar and return the chosen incident (None if there is nothing to show)."""
    st.sidebar.title("RCA Assistant")
    if not _status():
        return None
    response = api("GET", "/incidents")
    if response is None or response.status_code != 200:
        st.sidebar.error(error_message(response, "Could not load the incidents."))
        return None
    incidents = response.json()
    if not incidents:
        st.sidebar.info("No incidents yet. Load the dataset with the seed job, or add one below.")
        _new_incident_form()
        return None
    chosen = st.sidebar.selectbox(
        "Incident",
        incidents,
        format_func=lambda item: f"{item['incident_id']}  {item['severity']}  {item['title']}",
        help="Oldest first. The seeded incidents come from the synthetic dataset.",
    )
    with st.sidebar.expander("Add an incident"):
        _new_incident_form()
    return chosen


def _status() -> bool:
    """API, database and model status; False when nothing else can work."""
    response = api("GET", "/health")
    if response is None:
        st.sidebar.error(f"The API at {API} is not answering. Start it, then reload this page.")
        return False
    health = response.json()
    if not health.get("db"):
        st.sidebar.error("Database unavailable. The API retries on its own; reload in a minute.")
        return False
    if not health.get("llm"):
        st.sidebar.caption("Model off: reports are built from the evidence alone.")
        return True
    quota = api("GET", "/quota")
    if quota is not None and quota.status_code == 200:
        body = quota.json()
        left = min(body["left"].values()) if body["left"] else 0
        st.sidebar.caption(f"Model on. {left} requests left today; resets {body['resets_at_ist']}.")
        if left == 0:
            st.sidebar.warning("Daily model quota used up: reports are built from the evidence.")
    return True


def _new_incident_form() -> None:
    """A form for a ticket that is not in the dataset."""
    with st.form("new-incident", clear_on_submit=True):
        incident_id = st.text_input("Incident ID", placeholder="INC-5001")
        title = st.text_input("Title", placeholder="Checkout is failing for some users")
        symptom = st.text_area("What are users seeing?")
        severity = st.selectbox("Severity", SEVERITIES, index=1)
        reported_at = st.text_input(
            "Reported at (UTC)",
            value=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            help="ISO format. The logs read are the 30 minutes before and 10 after.",
        )
        affected = st.multiselect("Affected services", SERVICES)
        if st.form_submit_button("Add incident"):
            body = {
                "incident_id": incident_id,
                "title": title,
                "symptom": symptom,
                "severity": severity,
                "reported_at": reported_at,
                "affected_services": affected,
            }
            response = api("POST", "/incidents", json=body)
            if response is not None and response.status_code == 201:
                st.success(f"Added {incident_id}, reported {ist(response.json()['reported_at'])}.")
            else:
                st.error(error_message(response, "Could not add the incident."))
