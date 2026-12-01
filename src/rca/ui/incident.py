"""The incident at the top of the page, the Analyze button, and the live progress of a run."""

import time

import streamlit as st

from rca.ui.agents import AGENT_NAMES
from rca.ui.api_client import api, error_message
from rca.ui.style import SEVERITY_COLOURS
from rca.ui.text import ist

POLL_SECONDS = 0.8
MAX_POLLS = 400  # about five minutes, longer than the run deadline
FINISHED_LABELS = {
    "completed": "Analysis finished",
    "awaiting_review": "Analysis finished: waiting for your review",
    "failed": "Analysis failed",
}


def header(incident: dict) -> None:
    """The ticket as the user filed it: ID, severity, title, when, which services."""
    st.subheader(incident["incident_id"], anchor=False)
    with st.container(key="incident-title"):
        st.text(incident["title"])
    severity, reported, affected = st.columns([1, 2, 3])
    severity.caption("Severity")
    severity.badge(incident["severity"], color=SEVERITY_COLOURS.get(incident["severity"]))
    reported.caption("Reported")
    reported.text(ist(incident["reported_at"]))
    affected.caption("Services named in the ticket")
    affected.text(", ".join(incident["affected_services"]) or "None named")


def analyze_button(incident_id: str) -> dict | None:
    """Start an analysis when asked; return the finished run, or None."""
    if not st.button("Analyze incident", type="primary"):
        return None
    response = api("POST", "/analyze", json={"incident_id": incident_id})
    if response is None or response.status_code != 202:
        st.error(error_message(response, "Could not start the analysis."))
        return None
    return _follow(response.json()["run_id"])


def _follow(run_id: str) -> dict | None:
    """Poll the run, listing each agent as it finishes; return the run once it stops."""
    with st.status("Analysing the logs…", expanded=True) as status:
        shown = 0
        for _ in range(MAX_POLLS):
            response = api("GET", f"/runs/{run_id}")
            if response is None or response.status_code != 200:
                status.update(label="Lost contact with the API", state="error")
                return None
            run = response.json()
            finished = [step for step in run["steps"] if step["duration_ms"] is not None]
            for step in finished[shown:]:  # a step still running has no duration yet
                name = AGENT_NAMES.get(step["agent"], step["agent"])
                st.text(f"{name} done in {step['duration_ms'] / 1000:.1f} s")
            shown = len(finished)
            if run["status"] != "running":
                status.update(
                    label=FINISHED_LABELS[run["status"]],
                    state="error" if run["status"] == "failed" else "complete",
                    expanded=False,
                )
                return run
            time.sleep(POLL_SECONDS)
    return None
