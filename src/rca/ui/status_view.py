"""The incident's own status, set by people: not fixed yet, being worked on, or fixed.

This is separate from the review of the diagnosis. The assistant never applies fixes, so only a
person can say the problem is gone; the dashboard counts what is set here. A change is a
deliberate click: a review note that says "fixed" only offers the change, it never makes it by
itself. Wording is for readers who are not engineers.
"""

import streamlit as st

from rca.ui import learned_view
from rca.ui.api_client import api, error_message
from rca.ui.text import INCIDENT_STATUS_LABELS, label_safe, local_time, person

STATUS_COLOURS = {"open": "red", "in_progress": "blue", "resolved": "green"}
OTHER_CHECK = "I checked it another way (I'll explain in the note below)"
SUGGESTION_KEY = "status_suggestion"
SAVED_KEY = "status_saved"


def action_label(current: str, target: str) -> str:
    """The choice and button text for moving from `current` to `target`."""
    if target == "open":
        return "It's broken again (reopen)" if current == "resolved" else "Nobody is working on it"
    if target == "in_progress":
        return "Someone is working on it"
    return "It's fixed"


def suggest(incident_id: str, status: str | None, comment: str) -> None:
    """Remember that a review note reads as `status`, to offer the change on the next run.

    Side effect: stores the offer in the session; nothing is sent to the API.
    """
    if status:
        st.session_state[SUGGESTION_KEY] = {
            "incident_id": incident_id,
            "status": status,
            "comment": comment,
        }


def render(incident: dict, run: dict | None, user: str) -> None:
    """The status badge, any offer from a review note, the update form and the history."""
    incident_id = incident["incident_id"]
    response = api("GET", f"/incidents/{incident_id}/history")
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load whether this problem is fixed."))
        return
    state = response.json()
    saved = st.session_state.pop(SAVED_KEY, None)
    if saved:
        st.toast(saved)
    with st.container(border=True, key="incident-status"):
        badge_column, info_column = st.columns([2, 5], vertical_alignment="center")
        badge_column.caption("Is it fixed?")
        badge_column.badge(
            INCIDENT_STATUS_LABELS[state["status"]], color=STATUS_COLOURS[state["status"]]
        )
        info_column.caption(label_safe(_last_change(state)))
        _offer(incident, state, user)
        with st.expander("Update this"):
            _form(incident, state, run, user)
        if state["history"]:
            with st.expander(f"Past updates ({len(state['history'])})"):
                _history(state["history"])
        if state["status"] == "resolved":
            learned_view.offer(incident, run, state["history"], user)


def _last_change(state: dict) -> str:
    """Who updated it last and when, or what to do if nobody has yet."""
    if not state["history"]:
        return (
            "Nobody has updated this yet. When someone starts working on the problem, say so "
            "here. Once you have checked that everything works again, mark it as fixed."
        )
    last = state["history"][-1]
    return f"Updated by {person(last['changed_by'])} on {local_time(last['changed_at'])}."


def _offer(incident: dict, state: dict, user: str) -> None:
    """If the latest review note read as a status, offer that change as one click."""
    offer = st.session_state.get(SUGGESTION_KEY)
    if not offer or offer["incident_id"] != incident["incident_id"]:
        return
    if offer["status"] == state["status"]:
        st.session_state.pop(SUGGESTION_KEY)
        return
    label = INCIDENT_STATUS_LABELS[offer["status"]].lower()
    st.info(f"Your note says the problem is {label}. Do you want to update it to match?")
    yes, no, _ = st.columns([3, 2, 3])
    if yes.button(f"Yes: {action_label(state['status'], offer['status'])}", type="primary"):
        st.session_state.pop(SUGGESTION_KEY)
        body = {
            "status": offer["status"],
            "version": state["version"],
            "comment": offer["comment"],
            "changed_by": user,
        }
        _send(incident["incident_id"], body, offer["status"])
    if no.button("No, leave it"):
        st.session_state.pop(SUGGESTION_KEY)
        st.rerun()


def _form(incident: dict, state: dict, run: dict | None, user: str) -> None:
    """Choose what is happening now (fixed asks how it was confirmed), then save."""
    incident_id = incident["incident_id"]
    current = state["status"]
    targets = [status for status in INCIDENT_STATUS_LABELS if status != current]
    target = st.radio(
        "What is happening now?",
        targets,
        format_func=lambda status: action_label(current, status),
        horizontal=True,
        key=f"status-target-{incident_id}",
    )
    critical = incident["severity"] == "SEV1"
    # A saved update raises the version, which starts an empty form; a refused one keeps the note.
    with st.form(f"status-{incident_id}-{state['version']}"):
        check = None
        if target == "resolved":
            suggested = _checks(run, incident_id)
            check = st.selectbox(
                "How did you confirm it's fixed?",
                suggested + [OTHER_CHECK],
                help=(
                    "These are the checks the assistant suggested in its report (under "
                    "'How to confirm it's fixed'). Pick the one you did. If you checked "
                    "another way, pick the last option and describe it in the note."
                ),
            )
            if not suggested:
                st.caption(
                    "No suggested checks here yet: press Analyze incident first to get some, "
                    "or describe your check in the note."
                )
        needs_note = target == "resolved" and (critical or check == OTHER_CHECK)
        note = st.text_area(
            "Note (required for critical incidents)"
            if target == "resolved" and critical
            else "Note",
            max_chars=2000,
            placeholder="For example: renewed the VPN certificate at 10:40, staff connect again",
            key=f"status-note-{incident_id}-{state['version']}",
        )
        submitted = st.form_submit_button("Save", type="primary")
    if not submitted:
        return
    if needs_note and not note.strip():
        st.error("Please add a note saying how you confirmed it's fixed.")
        return
    body = {
        "status": target,
        "version": state["version"],
        "comment": note.strip() or None,
        "changed_by": user,
    }
    if check and check != OTHER_CHECK:
        body["verified_check"] = check
    _send(incident_id, body, target)


def _checks(run: dict | None, incident_id: str) -> list[str]:
    """The verification steps of this incident's report, if one is open on the page."""
    if not run or run.get("incident_id") != incident_id or not run.get("report"):
        return []
    return [step for step in run["report"].get("verification_steps", []) if step][:10]


def _send(incident_id: str, body: dict, target: str) -> None:
    """Post the change; rerun the page on success so every figure shows it at once."""
    response = api("POST", f"/incidents/{incident_id}/status", json=body)
    if response is not None and response.status_code == 200:
        label = INCIDENT_STATUS_LABELS[target].lower()
        st.session_state[SAVED_KEY] = f"Saved: {incident_id} is now marked as {label}"
        st.rerun()
    st.error(error_message(response, "Your update was not saved. Please try again."))


def _history(history: list[dict]) -> None:
    """One line per update, newest first, with how it was confirmed and the note under it."""
    for event in reversed(history):
        before = INCIDENT_STATUS_LABELS[event["from_status"]]
        after = INCIDENT_STATUS_LABELS[event["to_status"]]
        when, who = local_time(event["changed_at"]), person(event["changed_by"])
        st.text(f"{when}: {before} → {after}, by {who}")
        if event.get("verified_check"):
            st.text(f"  How it was confirmed: {event['verified_check']}")
        if event.get("comment"):
            st.text(f"  Note: {event['comment']}")
