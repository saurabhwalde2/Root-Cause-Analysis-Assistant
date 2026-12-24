"""Streamlit front end. Talks to the API only (never to the database). Started by ui/app.py,
which puts the sign-in pages in front of it.

It opens on the Incidents page (rca/ui/incidents_view.py): create an incident, or pick an earlier
one. The Investigate page shows one incident and reads top to bottom like its file: the ticket,
the verdict, four tabs (what to do, how each agent reached the answer, the evidence, the review),
then whether the problem is fixed. Each part lives in its own module under rca/ui/. The menu also
opens the dashboard (rca/ui/dashboard.py), which counts incidents by status and is where they are
assigned, the knowledge base, the learned fixes and, for leads, the team. Each page has its own
address (Streamlit keeps the Incidents page, the default one, at `/`), and `?incident=INC-1234`
opens that incident with its latest saved report.

Rendering rule: anything that came from logs, the knowledge base or the model is shown with
st.text, st.code or tables, never as Markdown or HTML, so it cannot render links or images.
Where Streamlit reads Markdown (captions, expander labels, warning and error boxes), such
values are escaped first with `text.label_safe`.
"""

import streamlit as st

from rca.ui import (
    agents,
    dashboard,
    evidence_view,
    health,
    incident,
    incidents_view,
    kb_view,
    learned_view,
    paste_view,
    report_view,
    review_view,
    status_view,
    style,
    team_view,
    web_view,
)
from rca.ui.api_client import api, error_message
from rca.ui.text import label_safe, readable, suggested_status

st.set_page_config(page_title="RCA Assistant", page_icon=style.ICON, layout="wide")
style.apply()
CHOSEN_KEY = "chosen_incident"  # the incident on the Investigate page
FINISHED_KEY = "analysis_finished"  # what to say once, after an analysis
PAGE_KEY = "page_shown"  # to notice when the person goes to another page
REVIEW_TAB = "Check the report"
USER_KEY = "signed_in_user"  # the API's answer to who is asking, read again on every run


def main() -> None:
    """The menu and the chosen page, for whoever is signed in."""
    st.logo(style.LOGO, size="large")
    user = team_view.signed_in()
    if user is None:
        return
    if st.session_state.get(USER_KEY, user)["username"] != user["username"]:
        st.session_state.clear()  # someone else signed in; the last person's report must not stay
    st.session_state[USER_KEY] = user
    pages = [
        INCIDENTS,
        INVESTIGATE,
        st.Page(_dashboard, title="Dashboard", icon=":material/bar_chart:", url_path="dashboard"),
        st.Page(
            _knowledge_base,
            title="Knowledge base",
            icon=":material/library_books:",
            url_path="knowledge-base",
        ),
        st.Page(
            _learned_fixes,
            title="Learned fixes",
            icon=":material/menu_book:",
            url_path="learned-fixes",
        ),
    ]
    if user["role"] == "lead":
        pages.append(
            st.Page(team_view.render_page, title="Team", icon=":material/group:", url_path="team")
        )
    page = st.navigation(pages)
    if st.session_state.get(PAGE_KEY) != page.url_path:
        incident.forget_run()  # a colleague, or an analysis left running, may have a newer one
    st.session_state[PAGE_KEY] = page.url_path
    team_view.account_box(user)
    new_box = st.sidebar.container()
    team_view.show_saved()
    page.run()
    with new_box:  # filled last, so an incident the page just opened is no longer listed
        team_view.new_assignments(_open_incident)


def _open_incident(incident_id: str) -> None:
    """Go to the incident's own page."""
    st.session_state[CHOSEN_KEY] = incident_id
    st.switch_page(INVESTIGATE)


def _incidents() -> None:
    """The first page: create an incident or pick an earlier one."""
    linked = st.query_params.get("incident")
    if linked and CHOSEN_KEY not in st.session_state:
        _open_incident(linked)  # a link to an incident from before this page existed
    if health.ready():
        incidents_view.render(st.session_state[USER_KEY], _open_incident)


def _dashboard() -> None:
    """The dashboard page; ticking an incident there offers to assign or open it."""
    if health.ready():
        dashboard.render(_picked)


def _picked(item: dict) -> None:
    """The incident ticked on the dashboard: who it is assigned to, and a way to open it."""
    with st.container(border=True, key="picked-incident"):
        st.text(f"{item['incident_id']} · {item['title']}")
        team_view.assignment(item, st.session_state[USER_KEY])
        if st.button("Open incident", icon=":material/troubleshoot:"):
            _open_incident(item["incident_id"])


def _knowledge_base() -> None:
    """The documents the assistant searches, and the form to add or update one."""
    if health.ready():
        kb_view.render_page()


def _learned_fixes() -> None:
    """The learned fixes page."""
    if health.ready():
        learned_view.render_page(
            st.session_state[USER_KEY]["role"] == "lead", lambda: st.switch_page(INCIDENTS)
        )


def _investigate() -> None:
    """Analyse one incident or open its saved report, read the answer, review it."""
    state = health.ready()
    if state is None:
        return
    if st.button("All incidents", type="tertiary", icon=":material/arrow_back:"):
        st.switch_page(INCIDENTS)
    chosen = _chosen()
    if chosen is None:
        return
    team_view.mark_seen(chosen, st.session_state[USER_KEY])
    button_box = incident.header(readable(chosen))
    run = incident.open_saved(chosen["incident_id"])
    finished = incident.analyze_button(
        chosen["incident_id"], again=run is not None, button_box=button_box
    )
    if finished is not None:
        st.session_state["run"] = finished
        st.session_state[FINISHED_KEY] = incident.FINISHED_LABELS[finished["status"]]
        st.rerun()  # so the button and the page show that there is a report now
    finished_words = st.session_state.pop(FINISHED_KEY, None)
    if finished_words:
        st.toast(finished_words)
    if run is None:
        st.caption(
            "Analyze incident reads the system logs from around the time this was reported "
            "and explains what went wrong first. It takes about half a minute."
        )
        health.model_note(state)
    else:
        _run(run)
    if st.button("Add logs", icon=":material/note_add:"):
        incidents_view.add_logs_to(chosen["incident_id"])
        st.switch_page(INCIDENTS)
    paste_view.added(chosen)
    st.divider()
    status_view.render(chosen, run)  # last: fix it first, then say so


def _chosen() -> dict | None:
    """The incident picked last, or the address's one; None, with the reason shown, if neither.

    Side effect: puts it in the address, so the address can be shared.
    """
    wanted = st.session_state.get(CHOSEN_KEY) or st.query_params.get("incident")
    if not wanted:
        st.subheader("Choose an incident on the Incidents page first.", anchor=False)
        return None
    st.session_state[CHOSEN_KEY] = wanted
    response = None
    if incidents_view.INCIDENT_NUMBER.match(wanted):
        response = api("GET", f"/incidents/{wanted}")
        if response is None or response.status_code not in (200, 404):
            st.error(error_message(response, "Could not load the incident."))
            return None
    if response is None or response.status_code == 404:
        st.warning(f"{label_safe(wanted[:40])} was not found. Choose one on the Incidents page.")
        return None
    st.query_params["incident"] = wanted
    return response.json()


def _run(run: dict) -> None:
    """Everything about one finished run."""
    st.divider()
    shown = readable(run)
    if not run.get("report"):
        st.error(label_safe(run.get("error") or "The run ended without a report."))
        with st.expander("How it was found"):
            agents.render(shown)
        return
    tabs_key = f"tabs-{run['run_id']}"

    def open_review() -> None:
        """Bring the review tab to the front."""
        st.session_state[tabs_key] = REVIEW_TAB

    report_view.verdict(shown, open_review)
    # Keyed with fixed labels, so a rerun (choosing a decision, saving it) keeps the open tab.
    # With "rerun" the open tab is in the session, where open_review can change it.
    fix, found, evidence, review = st.tabs(
        ["What to do", "How it worked this out", "Supporting evidence", REVIEW_TAB],
        key=tabs_key,
        on_change="rerun",
    )
    with fix:
        report_view.what_to_do(shown)
        decided = web_view.render(shown)
        if decided is not None:
            st.session_state["run"] = decided
            st.rerun()
    with found:
        st.caption(_run_summary(run))
        agents.render(shown)
    with evidence:
        evidence_view.render(shown)
    with review:
        updated = review_view.render(run)
        if updated is not None:
            st.session_state["run"] = updated
            st.session_state["review_saved"] = True
            comment = (updated.get("reviews") or [{}])[-1].get("comments") or ""
            status_view.suggest(updated["incident_id"], suggested_status(comment), comment)
            st.rerun()
    if st.session_state.pop("review_saved", False):
        st.toast(review_view.saved_message(run))


def _run_summary(run: dict) -> str:
    """Time, model calls and tokens for the whole run, in one line."""
    calls = f"{run['llm_calls']} time{'s' if run['llm_calls'] != 1 else ''}"
    if run.get("cache_hits"):
        calls += f" ({run['cache_hits']} reused from earlier)"
    tokens = run["tokens_in"] + run["tokens_out"]
    seconds = (run["latency_ms"] or 0) / 1000
    return (
        f"Took {seconds:.1f} seconds and asked the AI model {calls} ({tokens:,} tokens). "
        f"Reference for support: {run['run_id']}."
    )


INCIDENTS = st.Page(
    _incidents,
    title="Incidents",
    icon=":material/list_alt:",
    default=True,
)
INVESTIGATE = st.Page(
    _investigate,
    title="Investigate",
    icon=":material/troubleshoot:",
    url_path="investigate",
)
main()
