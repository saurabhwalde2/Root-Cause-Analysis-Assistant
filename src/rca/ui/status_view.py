"""The incident's own status, set by people: not fixed yet, being worked on, or fixed.

This is separate from the review of the diagnosis. The assistant never applies fixes, so only a
person can say the problem is gone; the dashboard counts what is set here. A change is a
deliberate click: a review note that says "fixed" only offers the change, it never makes it by
itself. Wording is for readers who are not engineers.
"""

import streamlit as st

from rca.ui import learned_view
from rca.ui.api_client import api, error_message
from rca.ui.style import STATUS_COLOURS
from rca.ui.text import INCIDENT_STATUS_LABELS, label_safe, person, short_time

OTHER_CHECK = "I checked it another way (I'll explain in the note below)"
SUGGESTION_KEY = "status_suggestion"
SAVED_KEY = "status_saved"


def action_label(current: str, target: str) -> str:
    """The button text for moving from `current` to `target`."""
    if target == "open":
        return "Reopen" if current == "resolved" else "Stop work"
    return "Start work" if target == "in_progress" else "Mark as fixed"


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


def render(incident: dict, run: dict | None) -> None:
    """The status, any offer from a review note, the buttons that change it, and the history."""
    incident_id = incident["incident_id"]
    response = api("GET", f"/incidents/{incident_id}/history")
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load whether this problem is fixed."))
        return
    state = response.json()
    saved = st.session_state.pop(SAVED_KEY, None)
    if saved:
        st.toast(saved)
    st.subheader("Is it fixed?", anchor=False)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(INCIDENT_STATUS_LABELS[state["status"]], color=STATUS_COLOURS[state["status"]])
        st.caption(label_safe(_last_change(state)), width="content")
    _offer(incident, state)
    _change(incident, state, run)
    if state["history"]:
        with st.expander(f"Past updates ({len(state['history'])})"):
            _history(state["history"])
    if state["status"] == "resolved":
        learned_view.offer(incident, run, state["history"])


def _last_change(state: dict) -> str:
    """Who updated it last and when, or what to do if nobody has yet."""
    if not state["history"]:
        return "Nobody has updated this yet."
    last = state["history"][-1]
    return f"Updated by {person(last['changed_by'])} on {short_time(last['changed_at'])}."


def _offer(incident: dict, state: dict) -> None:
    """If the latest review note read as a status, offer that change as one click."""
    offer = st.session_state.get(SUGGESTION_KEY)
    if not offer or offer["incident_id"] != incident["incident_id"]:
        return
    if offer["status"] == state["status"]:
        st.session_state.pop(SUGGESTION_KEY)
        return
    label = INCIDENT_STATUS_LABELS[offer["status"]].lower()
    st.info(f"Your note says the problem is {label}. Do you want to update it to match?")
    buttons = st.container(horizontal=True)
    if buttons.button(f"Yes: {action_label(state['status'], offer['status'])}", type="primary"):
        st.session_state.pop(SUGGESTION_KEY)
        body = {
            "status": offer["status"],
            "version": state["version"],
            "comment": offer["comment"],
        }
        _send(incident["incident_id"], body, offer["status"])
    if buttons.button("No, leave it"):
        st.session_state.pop(SUGGESTION_KEY)
        st.rerun()


def _choose(incident_id: str, target: str | None) -> None:
    """Remember which change the form is open for; None closes it."""
    st.session_state[f"status-target-{incident_id}"] = target


def _change(incident: dict, state: dict, run: dict | None) -> None:
    """A button for each change that makes sense now, or the short form of the one pressed."""
    incident_id, current = incident["incident_id"], state["status"]
    target = st.session_state.get(f"status-target-{incident_id}")
    if target and target != current:
        _form(incident, state, run, target)
        return
    with st.container(horizontal=True):
        for status in ("open", "in_progress", "resolved"):
            if status != current:
                st.button(
                    action_label(current, status),
                    key=f"status-{status}-{incident_id}",
                    on_click=_choose,
                    args=(incident_id, status),
                )


def _form(incident: dict, state: dict, run: dict | None, target: str) -> None:
    """A note for this change (fixed also asks how it was confirmed), then save."""
    incident_id = incident["incident_id"]
    critical = incident["severity"] == "SEV1"
    # A saved update raises the version, which starts an empty form; a refused one keeps the note.
    with st.form(f"status-{incident_id}-{state['version']}"):
        check = None
        if target == "resolved":
            suggested = _checks(run, incident_id)
            check = st.selectbox(
                "How did you confirm it's fixed?",
                suggested + [OTHER_CHECK],
            )
            if not suggested:
                st.caption(
                    "No suggested checks here yet: press Analyze incident first to get some, "
                    "or describe your check in the note."
                )
        web_run_id = _accepted_web_run(run, incident_id) if target == "resolved" else None
        by_web = web_run_id is not None and st.checkbox(
            "The web solution fixed it",
            help="Saves the web solution as a draft for the knowledge base. A lead approves it.",
        )
        needs_note = target == "resolved" and (critical or check == OTHER_CHECK)
        note = st.text_area(
            "Note (required for critical incidents)"
            if target == "resolved" and critical
            else "Note (needed if you checked it another way)"
            if target == "resolved"
            else "Note (optional)",
            max_chars=2000,
            placeholder="For example: renewed the VPN certificate at 10:40, staff connect again",
            key=f"status-note-{incident_id}-{state['version']}",
        )
        with st.container(horizontal=True):
            submitted = st.form_submit_button(action_label(state["status"], target), type="primary")
            cancelled = st.form_submit_button("Cancel")
    if cancelled:
        _choose(incident_id, None)
        st.rerun()
    if not submitted:
        return
    if needs_note and not note.strip():
        st.error("Please add a note saying how you confirmed it's fixed.")
        return
    body = {
        "status": target,
        "version": state["version"],
        "comment": note.strip() or None,
    }
    if check and check != OTHER_CHECK:
        body["verified_check"] = check
    _send(incident_id, body, target, web_run_id if by_web else None)


def _accepted_web_run(run: dict | None, incident_id: str) -> str | None:
    """The open run's ID, if it is this incident's and its web solution was accepted."""
    if not run or run.get("incident_id") != incident_id:
        return None
    accepted = (run.get("web_suggestion") or {}).get("decision") == "accepted"
    return run["run_id"] if accepted else None


def _checks(run: dict | None, incident_id: str) -> list[str]:
    """The verification steps of this incident's report, if one is open on the page."""
    if not run or run.get("incident_id") != incident_id or not run.get("report"):
        return []
    return [step for step in run["report"].get("verification_steps", []) if step][:10]


def _send(incident_id: str, body: dict, target: str, web_run_id: str | None = None) -> None:
    """Post the change; rerun the page on success so every figure shows it at once.

    `web_run_id` is the run whose web solution fixed it; that solution is then saved as a draft.
    """
    response = api("POST", f"/incidents/{incident_id}/status", json=body)
    if response is not None and response.status_code == 200:
        _choose(incident_id, None)
        label = INCIDENT_STATUS_LABELS[target].lower()
        st.session_state[SAVED_KEY] = f"Saved: {incident_id} is now marked as {label}"
        if web_run_id:
            draft = api("POST", f"/runs/{web_run_id}/web-suggestion/kb-draft")
            st.session_state[SAVED_KEY] += (
                ". The web solution waits for a lead on Learned fixes"
                if draft is not None and draft.status_code == 201
                else ". The web solution was not saved: use Save this as a known problem"
            )
        st.rerun()
    st.error(error_message(response, "Your update was not saved. Please try again."))


def _history(history: list[dict]) -> None:
    """One line per update, newest first, with how it was confirmed and the note under it."""
    for event in reversed(history):
        before = INCIDENT_STATUS_LABELS[event["from_status"]]
        after = INCIDENT_STATUS_LABELS[event["to_status"]]
        when, who = short_time(event["changed_at"]), person(event["changed_by"])
        st.text(f"{when}: {before} → {after}, by {who}")
        if event.get("verified_check"):
            st.text(f"  How it was confirmed: {event['verified_check']}")
        if event.get("comment"):
            st.text(f"  Note: {event['comment']}")
