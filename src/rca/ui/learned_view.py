"""Learned fixes: save a fixed incident as a known problem, and approve drafts for publishing.

A draft is only a proposal. It reaches the knowledge base when a person approves it here and
whoever runs the system publishes approved drafts with `rca-kb-learn`. Draft text is shown with
st.text, never as Markdown: it is typed by people and may hold anything.
"""

import math
import re

import streamlit as st

from rca.taxonomy import RootCauseCategory, active_services
from rca.ui.api_client import api, error_message
from rca.ui.text import agreed_diagnosis, category_name, label_safe, local_time, person

CATEGORIES = [category.value for category in RootCauseCategory if category.value != "UNKNOWN"]
SERVICES = [service.value for service in active_services()]
ERROR_CODE = re.compile(r"^[A-Z]{2,6}-\d{4}$")  # as the API checks it (schemas/api.py)
DRAFT_STATES = {
    "draft": "Waiting for approval",
    "approved": "Approved, waiting to be published",
    "published": "Published to the knowledge base",
    "rejected": "Rejected",
}
SAVED_KEY = "draft_saved"
PAGE_SIZE = 25  # drafts of one state shown at a time


def prefill(incident: dict, run: dict | None, history: list[dict]) -> dict:
    """Starting values for a draft: the ticket, the report if one is open, and the fix note.

    The fix and how it was confirmed come from the latest change to "fixed" in the history.
    """
    fixed = next((event for event in reversed(history) if event["to_status"] == "resolved"), {})
    open_run = run if run and run.get("incident_id") == incident["incident_id"] else {}
    report = open_run.get("report") or {}
    # A reviewer's correction wins over the report's own answer.
    category, origin, _ = agreed_diagnosis(open_run) if report else (None, None, False)
    return {
        "title": incident["title"],
        "category": category if category in CATEGORIES else None,
        "origin_service": origin if origin in SERVICES else None,
        "error_codes": _origin_codes(run, incident["incident_id"]),
        "symptoms": incident.get("symptom") or incident["title"],
        "cause": report.get("summary") or "",
        "fix": fixed.get("comment") or "",
        "verification": fixed.get("verified_check") or "",
    }


def parse_codes(text: str) -> tuple[list[str], list[str]]:
    """Error codes typed as a comma-separated list: (valid codes, rejected entries)."""
    entries = [entry.strip().upper() for entry in text.split(",") if entry.strip()]
    valid = [entry for entry in entries if ERROR_CODE.match(entry)]
    return list(dict.fromkeys(valid))[:5], [entry for entry in entries if entry not in valid]


def offer(incident: dict, run: dict | None, history: list[dict]) -> None:
    """Under a fixed incident: its draft's state, or a form to save it as a known problem."""
    saved = st.session_state.pop(SAVED_KEY, None)
    if saved:
        st.toast(saved)
    response = api("GET", "/kb-drafts", params={"incident_id": incident["incident_id"]})
    if response is None or response.status_code != 200:
        return
    mine = response.json()
    waiting = next((draft for draft in mine if draft["status"] in ("draft", "approved")), None)
    if waiting:
        st.caption(
            f"Saved as a known problem: {DRAFT_STATES[waiting['status']].lower()} "
            "(see Learned fixes)."
        )
        return
    published = next((draft for draft in mine if draft["status"] == "published"), None)
    if published:
        st.caption(f"Already in the knowledge base as {published['published_doc_id']}.")
    with st.expander("Save this as a known problem"):
        _draft_form(incident, prefill(incident, run, history))


def _draft_form(incident: dict, start: dict) -> None:
    """The draft fields, filled in from the ticket, the report and the fix note."""
    st.caption(
        "Next time something similar happens, the assistant can find this fix. A lead must "
        "approve it first, on the Learned fixes page."
    )
    incident_id = incident["incident_id"]
    with st.form(f"kb-draft-{incident_id}"):
        title = st.text_input("Short title", value=start["title"], max_chars=200)
        symptoms = st.text_area("What users saw", value=start["symptoms"], max_chars=1000)
        cause = st.text_area("What caused it", value=start["cause"], max_chars=1000)
        fix = st.text_area("What fixed it", value=start["fix"], max_chars=2000)
        verification = st.text_input(
            "How you confirmed it was fixed", value=start["verification"], max_chars=500
        )
        category_column, origin_column = st.columns(2)
        category = category_column.selectbox(
            "Type of problem",
            CATEGORIES,
            index=CATEGORIES.index(start["category"]) if start["category"] else None,
            format_func=category_name,
            placeholder="Leave empty if it fits none",
        )
        origin = origin_column.selectbox(
            "Where it started",
            SERVICES,
            index=SERVICES.index(start["origin_service"]) if start["origin_service"] else None,
            placeholder="Leave empty if not known",
        )
        codes_text = st.text_input(
            "Error codes seen (optional, comma-separated)",
            value=", ".join(start["error_codes"]),
            help="For example PAY-4012. They help the search find this fix again.",
        )
        submitted = st.form_submit_button("Save as a draft", type="primary")
    if not submitted:
        return
    codes, rejected = parse_codes(codes_text)
    if rejected:
        st.error(f"Not an error code: {label_safe(', '.join(rejected))}. Use the form ABC-1234.")
        return
    body = {
        "title": title.strip(),
        "symptoms": symptoms.strip(),
        "cause": cause.strip(),
        "fix": fix.strip(),
        "verification": verification.strip() or None,
        "category": category,
        "origin_service": origin,
        "error_codes": codes,
    }
    if min(len(body["title"]), len(body["symptoms"]), len(body["cause"]), len(body["fix"])) < 3:
        st.error("Please fill in the title, what users saw, what caused it and what fixed it.")
        return
    response = api("POST", f"/incidents/{incident_id}/kb-drafts", json=body)
    if response is not None and response.status_code == 201:
        st.session_state[SAVED_KEY] = "Saved as a draft. A lead can approve it on Learned fixes."
        st.rerun()
    st.error(error_message(response, "The draft was not saved. Please try again."))


def render_page(can_decide: bool) -> None:
    """The Learned fixes page: drafts to approve, approved ones to publish, and the rest.

    Only a lead can decide; the API refuses anyone else.
    """
    st.title("Learned fixes", anchor=False)
    st.caption(
        "Fixes that engineers saved from fixed incidents. Approve one only if the fix is right "
        "and safe to suggest again. Approved fixes join the knowledge base when they are "
        "published."
    )
    saved = st.session_state.pop(SAVED_KEY, None)
    if saved:
        st.toast(saved)
    found = 0
    for status, title in DRAFT_STATES.items():
        page_key = f"drafts_page_{status}"
        page = st.session_state.get(page_key, 1)
        params = {"status": status, "limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE}
        response = api("GET", "/kb-drafts", params=params)
        if response is None or response.status_code != 200:
            st.error(error_message(response, "Could not load the learned fixes."))
            return
        total = int(response.headers["x-total-count"])
        if not total:
            continue
        found += total
        pages = math.ceil(total / PAGE_SIZE)
        if page > pages:  # the last draft on the last page was just decided
            st.session_state[page_key] = pages
            st.rerun()
        st.markdown(f"**{title} ({total})**")
        if status == "approved":
            st.caption(
                "These are not in the knowledge base yet. Whoever runs the system adds them."
            )
        if pages > 1:
            st.selectbox(f"Page (of {pages}, newest first)", range(1, pages + 1), key=page_key)
        for draft in response.json():
            _draft_card(draft, can_decide)
    if not found:
        st.info(
            "No learned fixes yet. Mark an incident as fixed, then use “Save this as a known "
            "problem” under it."
        )


def _draft_card(draft: dict, can_decide: bool) -> None:
    """One draft: its fields as plain text, and Approve / Reject for a lead while it is waiting."""
    with st.container(border=True, key=f"draft-{draft['draft_id']}"):
        st.text(f"{draft['title']}  ({draft['incident_id']})")
        for label, key in (
            ("What users saw", "symptoms"),
            ("What caused it", "cause"),
            ("What fixed it", "fix"),
            ("How it was confirmed", "verification"),
        ):
            if draft.get(key):
                label_column, value_column = st.columns([1, 4])
                label_column.caption(label)
                value_column.text(draft[key])
        details = [
            category_name(draft["category"]) if draft.get("category") else "type not set",
            f"started in {draft['origin_service']}" if draft.get("origin_service") else "",
            ", ".join(draft.get("error_codes") or []),
        ]
        st.caption(label_safe(" · ".join(part for part in details if part)))
        line = f"Written by {person(draft['created_by'])} on {local_time(draft['created_at'])}"
        if draft.get("decided_by"):
            decided_by, decided_at = person(draft["decided_by"]), local_time(draft["decided_at"])
            line += f"; {draft['status']} by {decided_by} on {decided_at}"
        if draft.get("published_doc_id"):
            line += f"; knowledge-base ID {draft['published_doc_id']}"
        st.caption(label_safe(line + "."))
        if draft["status"] != "draft" or not can_decide:
            return
        approve, reject, _ = st.columns([1, 1, 4])
        if approve.button("Approve", type="primary", key=f"approve-{draft['draft_id']}"):
            _decide(draft, "approve")
        if reject.button("Reject", key=f"reject-{draft['draft_id']}"):
            _decide(draft, "reject")


def _decide(draft: dict, decision: str) -> None:
    """Send the decision; rerun on success so the draft moves to its new group."""
    response = api("POST", f"/kb-drafts/{draft['draft_id']}/decision", json={"decision": decision})
    if response is not None and response.status_code == 200:
        word = "approved" if decision == "approve" else "rejected"
        st.session_state[SAVED_KEY] = f"Draft {word}."
        st.rerun()
    st.error(error_message(response, "The decision was not saved. Please try again."))


def _origin_codes(run: dict | None, incident_id: str) -> list[str]:
    """The error codes the knowledge search used, from the run open on the page."""
    if not run or run.get("incident_id") != incident_id:
        return []
    for step in run.get("steps", []):
        knowledge = (step.get("output") or {}).get("knowledge")
        if knowledge:
            return [code for code in knowledge.get("query_codes", []) if ERROR_CODE.match(code)][:5]
    return []
