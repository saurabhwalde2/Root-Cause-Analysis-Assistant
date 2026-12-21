"""The incident at the top of the page, the Analyze button, and the live progress of a run."""

import time

import streamlit as st

from rca.ui.agents import AGENT_NAMES
from rca.ui.api_client import api, error_message
from rca.ui.style import SEVERITY_COLOURS
from rca.ui.text import severity_name, with_utc

POLL_SECONDS = 0.8
MAX_POLLS = 400  # about five minutes, longer than the run deadline
KEEP_FOLLOWING = "Keep following the analysis"
FINISHED_LABELS = {
    "completed": "Analysis finished",
    "awaiting_review": "Analysis finished: a person needs to check the report",
    "failed": "The analysis could not finish",
}
DASHBOARD_PAGE = 500  # the most rows one GET /dashboard returns


def header(incident: dict) -> None:
    """The ticket as the user filed it: ID, title, severity, when, systems, what users see."""
    st.title(incident["incident_id"], anchor=False)
    with st.container(key="incident-title"):
        st.text(incident["title"])
    severity, reported, affected = st.columns([3, 4, 5])
    code = incident["severity"]
    severity.caption("Severity")
    severity.badge(severity_name(code), color=SEVERITY_COLOURS.get(code))
    reported.caption("Reported on")
    reported.text(with_utc(incident["reported_at"]))
    affected.caption("Systems the reporter said were affected")
    affected.text(", ".join(incident["affected_services"]) or "None named")
    if incident.get("symptom"):
        st.caption("What users are seeing")
        st.text(incident["symptom"])


def open_saved(incident_id: str) -> dict | None:
    """The incident's run on the page, or its latest saved one, looked up once per visit.

    Side effect: keeps it in the session; a run still going is offered to follow instead.
    """
    run = st.session_state.get("run")
    if run and run.get("incident_id") == incident_id:
        return run
    if st.session_state.get("looked_up") == incident_id:
        return None
    found, run = _latest_run(incident_id)
    if not found:
        st.caption("Could not check for a saved report. Reload the page to try again.")
        return None
    st.session_state["looked_up"] = incident_id
    st.session_state["run"] = None
    if run and run["status"] == "running":
        st.session_state["unfinished_run"] = (incident_id, run["run_id"])
        return None
    st.session_state["run"] = run
    return run


def _latest_run(incident_id: str) -> tuple[bool, dict | None]:
    """Whether the API could answer, and the incident's latest run if it has one."""
    offset = 0
    while True:
        response = api("GET", "/dashboard", params={"offset": offset})
        if response is None or response.status_code != 200:
            return False, None
        body = response.json()
        row = next((r for r in body["incidents"] if r["incident_id"] == incident_id), None)
        offset += DASHBOARD_PAGE
        if row or offset >= body["total"]:
            break
    if not row or not row["run_id"]:
        return True, None
    response = api("GET", f"/runs/{row['run_id']}")
    if response is None or response.status_code != 200:
        return False, None
    return True, response.json()


def analyze_button(incident_id: str, again: bool = False) -> dict | None:
    """Start an analysis when asked, or pick up one the page stopped following.

    `again` says a report is already on the page, so the button steps back.

    Returns the finished run, or None. Side effect: remembers in the session a run that was
    still going when polling ended, so "Keep following" reads it instead of starting another.
    """
    unfinished = st.session_state.get("unfinished_run")
    keep_shown = bool(unfinished and unfinished[0] == incident_id)
    if keep_shown and st.button(KEEP_FOLLOWING, key="keep_following"):
        run_id = unfinished[1]
    elif st.button(
        "Analyze again" if again else "Analyze incident",
        type="secondary" if again else "primary",
    ):
        response = api("POST", "/analyze", json={"incident_id": incident_id})
        if response is None or response.status_code != 202:
            st.error(error_message(response, "The analysis could not start. Please try again."))
            return None
        run_id = response.json()["run_id"]
    else:
        return None
    run = _follow(incident_id, run_id)
    if run is None and not keep_shown and st.session_state.get("unfinished_run"):
        # Same key as the button above, so clicking it resumes on the next rerun.
        st.button(KEEP_FOLLOWING, key="keep_following")
    return run


def _follow(incident_id: str, run_id: str) -> dict | None:
    """Poll the run, listing each agent as it finishes; return the run once it stops."""
    with st.status("Reading the system logs…", expanded=True) as status:
        shown = 0
        for _ in range(MAX_POLLS):
            response = api("GET", f"/runs/{run_id}")
            if response is None or response.status_code != 200:
                status.update(label="Lost contact with the server", state="error")
                return None
            run = response.json()
            finished = [step for step in run["steps"] if step["duration_ms"] is not None]
            for step in finished[shown:]:  # a step still running has no duration yet
                name = AGENT_NAMES.get(step["agent"], step["agent"])
                st.text(f"{name} ({step['duration_ms'] / 1000:.1f} seconds)")
            shown = len(finished)
            if run["status"] != "running":
                st.session_state.pop("unfinished_run", None)
                status.update(
                    label=FINISHED_LABELS[run["status"]],
                    state="error" if run["status"] == "failed" else "complete",
                    expanded=False,
                )
                return run
            time.sleep(POLL_SECONDS)
        # A run queued behind others can outlast the polling; it keeps going in the API.
        st.session_state["unfinished_run"] = (incident_id, run_id)
        status.update(
            label=f"Still working on it. Press “{KEEP_FOLLOWING}” in a minute.",
            state="error",
            expanded=False,
        )
    return None
