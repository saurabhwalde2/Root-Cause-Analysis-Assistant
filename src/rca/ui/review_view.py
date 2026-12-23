"""The Review tab: approve, correct or reject the report, judge each fix step, and earlier
decisions."""

import streamlit as st

from rca.taxonomy import RootCauseCategory, active_services
from rca.ui.api_client import api, error_message
from rca.ui.text import category_name, local_time, person, plain_reason

CATEGORIES = [category.value for category in RootCauseCategory]
SERVICES = [service.value for service in active_services()]
DECISIONS = {
    "approved": "Looks right: the cause and the suggested fix make sense",
    "corrected": "Partly wrong: I know the real cause or where it started",
    "rejected": "Not useful: the report is wrong or does not help",
}
SUBMIT_LABELS = {
    "approved": "Save: looks right",
    "corrected": "Save my correction",
    "rejected": "Save: not useful",
}
# A reviewer's view of one fix step; "Not judged" sends nothing for that step.
NOT_JUDGED = "not_judged"
STEP_VERDICTS = {
    NOT_JUDGED: "Not judged",
    "good": "Good",
    "wrong": "Wrong",
    "not_tried": "Not tried",
}
# How a stored decision reads in the list of past decisions.
PAST_DECISIONS = {
    "approved": "Marked as right",
    "corrected": "Corrected",
    "rejected": "Marked as not useful",
}


def saved_message(run: dict) -> str:
    """What the toast says after a review is stored, from the latest decision."""
    latest = (run.get("reviews") or [{}])[-1].get("decision")
    return {
        "approved": "Saved: the report looks right",
        "corrected": "Saved: your correction",
        "rejected": "Saved: the report is not useful",
    }.get(latest, "Your answer is saved")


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


def step_verdicts(choices: dict[int, tuple[str, str]]) -> list[dict]:
    """The verdicts to send, from {step number: (verdict, note)}; unjudged steps are left out."""
    verdicts = []
    for order, (verdict, note) in sorted(choices.items()):
        if verdict == NOT_JUDGED:
            continue
        verdicts.append({"order": order, "verdict": verdict, "note": note.strip() or None})
    return verdicts


def render(run: dict) -> dict | None:
    """Earlier reviews, then the review form; return the updated run after a submit.

    A run that already has a decision shows it, and the form only after "Change this answer".
    """
    change_key = f"change-decision-{run['run_id']}"
    if st.session_state.pop("answered_meanwhile", None) == run["run_id"]:
        st.warning(
            "Someone else checked this report while you had it open, so your answer was not "
            "saved. Their answer is below, and what you typed is still in the form. Save again "
            "only if you want to change their answer."
        )
        # A form that is not drawn loses what was typed, so it stays open.
        st.session_state[change_key] = True
    if run["status"] == "awaiting_review":
        reasons = run.get("review_reasons") or ["the assistant asked for a person to check it"]
        st.caption("A person needs to check this report before anyone acts on it, because:")
        for reason in reasons:
            st.text(f"- {plain_reason(reason)}")
    for past in run.get("reviews", []):
        decision = PAST_DECISIONS.get(past["decision"], past["decision"])
        line = f"{decision} by {person(past['reviewer'])} on {local_time(past['reviewed_at'])}"
        if past["decision"] == "corrected":
            corrected = past.get("corrected_category")
            line += f": {category_name(corrected)}" if corrected else ""
            line += (
                f", started in {past['corrected_origin']}" if past.get("corrected_origin") else ""
            )
        st.text(line)
        if past.get("comments"):
            st.text(f"  Note: {past['comments']}")
        for verdict in past.get("step_verdicts") or []:
            note = f": {verdict['note']}" if verdict.get("note") else ""
            label = STEP_VERDICTS.get(verdict["verdict"], verdict["verdict"])
            st.text(f"  Step {verdict['order']}: {label}{note}")
    if run["status"] not in ("awaiting_review", "completed"):
        return None
    if run["status"] == "completed" and run.get("reviews"):
        st.caption(
            "Someone has already checked this report. Whether the problem itself is fixed is "
            "shown at the top of the page."
        )
        if not st.toggle("Change this answer", key=change_key):
            return None
    return _form(run)


def _form(run: dict) -> dict | None:
    """The decision first (it changes what the form asks), then the fields and the submit."""
    report = run.get("report") or {}
    decision = st.radio(
        "Is this report right?",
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
                "What actually caused it",
                CATEGORIES,
                index=CATEGORIES.index(current),
                format_func=category_name,
            )
            origin_now = report.get("origin_service")
            origin = st.selectbox(
                "Which system it started in",
                SERVICES,
                index=SERVICES.index(origin_now) if origin_now in SERVICES else None,
                placeholder="The assistant could not tell; choose one if you know",
            )
        choices = _step_choices(run)
        comments = st.text_area(
            "Note (optional)",
            max_chars=2000,
            placeholder="Anything others should know about this report",
        )
        if not st.form_submit_button(SUBMIT_LABELS[decision], type="primary"):
            return None
    if decision == "corrected":
        changed = correction_fields(report, category, origin)
        if not changed:
            st.error("Pick a different cause or system, or choose “Looks right”.")
            return None
        body |= changed
    body["comments"] = comments or None
    body["step_verdicts"] = step_verdicts(choices)
    body["reviews_seen"] = len(run.get("reviews") or [])
    response = api("POST", f"/runs/{run['run_id']}/review", json=body)
    if response is not None and response.status_code == 200:
        return response.json()
    if response is not None and response.status_code == 409:
        _show_newer_review(run)
    st.error(error_message(response, "Your answer was not saved. Please try again."))
    return None


def _show_newer_review(run: dict) -> None:
    """Draw the page again with the reviews added since it was opened, if there are any."""
    response = api("GET", f"/runs/{run['run_id']}")
    if response is None or response.status_code != 200:
        return
    current = response.json()
    if len(current["reviews"]) > len(run.get("reviews") or []):
        st.session_state["run"] = current
        st.session_state["answered_meanwhile"] = run["run_id"]
        st.rerun()


def _step_choices(run: dict) -> dict[int, tuple[str, str]]:
    """One verdict and an optional note per suggested fix step, inside the review form."""
    steps = (run.get("report") or {}).get("recommended_fix") or []
    if not steps:
        return {}
    st.caption(
        "Optional: judge each suggested step. Good means it was right (or worked), Wrong "
        "means it would not help or is unsafe, Not tried means nobody has done it yet."
    )
    choices = {}
    for step in steps:
        order = step["order"]
        # With the run in the key, answers left by a failed save stay with their own report.
        field = f"{run['run_id']}-{order}"
        st.text(f"{order}. {step['action']}")
        verdict_column, note_column = st.columns([3, 2], vertical_alignment="bottom")
        verdict = verdict_column.radio(
            f"Step {order}",
            list(STEP_VERDICTS),
            format_func=STEP_VERDICTS.get,
            horizontal=True,
            label_visibility="collapsed",
            key=f"step-verdict-{field}",
        )
        note = note_column.text_input(
            f"Why, for step {order} (optional)",
            max_chars=500,
            label_visibility="collapsed",
            placeholder="Why (optional)",
            key=f"step-note-{field}",
        )
        choices[order] = (verdict, note)
    return choices
