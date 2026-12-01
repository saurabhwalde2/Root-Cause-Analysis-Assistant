"""The Review tab: approve, correct or reject the report, and earlier decisions."""

import streamlit as st

from rca.taxonomy import RootCauseCategory, ServiceId
from rca.ui.api_client import api, error_message
from rca.ui.text import category_name, ist

CATEGORIES = [category.value for category in RootCauseCategory]
SERVICES = [service.value for service in ServiceId]
DECISIONS = {
    "approved": "Approve: the cause and the fix are right",
    "corrected": "Correct: the cause or the origin is wrong",
    "rejected": "Reject: the report is not useful",
}
SUBMIT_LABELS = {
    "approved": "Approve report",
    "corrected": "Save correction",
    "rejected": "Reject report",
}


def saved_message(run: dict) -> str:
    """What the toast says after a review is stored, from the latest decision."""
    latest = (run.get("reviews") or [{}])[-1].get("decision")
    return {
        "approved": "Report approved",
        "corrected": "Correction saved",
        "rejected": "Report rejected",
    }.get(latest, "Review saved")


def correction_fields(report: dict, category: str, origin: str | None) -> dict[str, str]:
    """Only what the reviewer changed: the cause, the starting service, or both.

    The form starts on the report's own answer, so sending both fields every time would record
    an unchanged value as a correction (and an empty correction would pass the API's check).
    """
    fields = {}
    if category != report.get("root_cause_category", "UNKNOWN"):
        fields["corrected_category"] = category
    if origin is not None and origin != report.get("origin_service"):
        fields["corrected_origin"] = origin
    return fields


def render(run: dict) -> dict | None:
    """Earlier reviews, then the review form; return the updated run after a submit."""
    if run["status"] == "awaiting_review":
        reasons = run.get("review_reasons") or ["the run asked for a person to check it"]
        st.caption("This report waits for a decision because:")
        for reason in reasons:
            st.text(f"- {reason}")
    for past in run.get("reviews", []):
        line = f"{past['decision'].capitalize()} by {past['reviewer']}, {ist(past['reviewed_at'])}"
        if past["decision"] == "corrected":
            corrected = past.get("corrected_category")
            line += f": {category_name(corrected)}" if corrected else ""
            line += (
                f", starting in {past['corrected_origin']}" if past.get("corrected_origin") else ""
            )
        st.text(line)
        if past.get("comments"):
            st.text(f"  “{past['comments']}”")
    if run["status"] not in ("awaiting_review", "completed"):
        return None
    return _form(run)


def _form(run: dict) -> dict | None:
    """The decision first (it changes what the form asks), then the fields and the submit."""
    report = run.get("report") or {}
    decision = st.radio(
        "Your decision",
        list(DECISIONS),
        format_func=DECISIONS.get,
        key=f"decision-{run['run_id']}",
    )
    with st.form(f"review-{run['run_id']}"):
        body: dict = {"decision": decision}
        category, origin = None, None
        if decision == "corrected":
            current = report.get("root_cause_category", "UNKNOWN")
            category = st.selectbox(
                "Right cause",
                CATEGORIES,
                index=CATEGORIES.index(current),
                format_func=lambda value: f"{category_name(value)} ({value})",
            )
            origin_now = report.get("origin_service")
            origin = st.selectbox(
                "Right starting service",
                SERVICES,
                index=SERVICES.index(origin_now) if origin_now in SERVICES else None,
                placeholder="Not found by the analysis; choose one if you know it",
            )
        comments = st.text_area("Comments (optional)", max_chars=2000)
        if not st.form_submit_button(SUBMIT_LABELS[decision], type="primary"):
            return None
    if decision == "corrected":
        changed = correction_fields(report, category, origin)
        if not changed:
            st.error("Change the cause or the starting service, or choose Approve.")
            return None
        body |= changed
    body["comments"] = comments or None
    response = api("POST", f"/runs/{run['run_id']}/review", json=body)
    if response is not None and response.status_code == 200:
        return response.json()
    st.error(error_message(response, "The review was not saved."))
    return None
