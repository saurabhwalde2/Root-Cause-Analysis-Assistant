"""The solution suggested from the web, and the buttons to accept or reject it.

It comes from web pages, so all of it is plain text and only https addresses become links.
"""

from urllib.parse import urlsplit

import streamlit as st

from rca.ui.api_client import api, error_message
from rca.ui.style import RISK_COLOURS, label
from rca.ui.text import label_safe, person, sentence_start, short_time
from rca.web.tavily_client import is_safe_link

DECIDED = {"accepted": "Accepted as worth trying", "rejected": "Rejected"}


def render(run: dict) -> dict | None:
    """The suggestion under the report's own steps; the updated run after a decision, else None."""
    found = run.get("web_suggestion")
    if not found:
        return None
    st.subheader("Suggested from the web", anchor=False)
    if found["outcome"] != "suggested":
        _nothing(found)
        return None
    if found["decision"] == "rejected":
        _decided(found)
        with st.expander("Show the rejected suggestion"):
            _suggestion(found)
            return _decide(run)
    st.warning(
        "Not confirmed. This comes from web pages, not from your logs or known problems. Check "
        "it before you try anything on a live system."
    )
    _suggestion(found)
    if found["decision"] is None:
        return _decide(run)
    _decided(found)
    with st.expander("Change this decision"):
        return _decide(run)


def _nothing(found: dict) -> None:
    """Why there is no suggestion, and what would give the next search more to go on."""
    if found["outcome"] == "failed":
        st.text(f"{sentence_start(found['problem'])}. You can analyze again later.")
        return
    if found["query"]:
        st.text("The web search found nothing useful for this problem.")
        st.caption(label_safe(f"Searched for: {found['query']}"))
    else:
        st.text("There were not enough error words to search the web with.")
    st.text(
        "What would help: an exact error line, a request ID, or the action that failed. Use Add "
        "logs below, then analyze again."
    )


def _suggestion(found: dict) -> None:
    """The possible cause, the steps with their sources, and the words that were searched for."""
    if found["cause"]:
        label("Possible cause")
        st.text(found["cause"])
    label("Steps to try")
    for number, step in enumerate(found["steps"], start=1):
        with st.container(horizontal=True, key=f"web-step-{number}"):
            st.text(f"{number}. {step['action']} [{step['source']}]", width="stretch")
            risk = step["risk"]
            st.badge(f"{risk.capitalize()} risk", color=RISK_COLOURS.get(risk, "gray"))
        for name, key in (("How", "how"), ("How to check", "check")):
            if step.get(key):
                label_column, value_column = st.columns([1, 7])
                with label_column:
                    label(name)
                value_column.text(sentence_start(step[key]))
    label("Sources")
    for source in found["sources"]:
        st.text(f"[{source['number']}] {source['title']}")
        if is_safe_link(source["url"]):
            site = urlsplit(source["url"]).hostname or ""
            st.link_button(
                label_safe(f"Open {site}"),
                source["url"],
                type="tertiary",
                icon=":material/open_in_new:",
            )
    st.caption(label_safe(f"Searched for: {found['query']}"))


def _decided(found: dict) -> None:
    """Who decided what, when and why."""
    st.text(
        f"{DECIDED[found['decision']]} by {person(found['decided_by'])} "
        f"on {short_time(found['decided_at'])}"
    )
    if found["reason"]:
        st.text(f"Reason: {found['reason']}")


def _decide(run: dict) -> dict | None:
    """The two buttons and an optional reason; the updated run once the decision is stored."""
    with st.form(f"web-decision-{run['run_id']}"):
        reason = st.text_input("Reason (optional)", max_chars=500)
        st.caption("Accepting runs nothing and does not close the incident.")
        with st.container(horizontal=True):
            accepted = st.form_submit_button("Accept: worth trying", type="primary")
            rejected = st.form_submit_button("Reject")
    if not accepted and not rejected:
        return None
    body = {"decision": "accepted" if accepted else "rejected", "reason": reason.strip() or None}
    response = api("POST", f"/runs/{run['run_id']}/web-suggestion/decision", json=body)
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not save your decision. Please try again."))
        return None
    return response.json()
