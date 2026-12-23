"""Streamlit front end. Talks to the API only (never to the database). Started by ui/app.py,
which puts the sign-in pages in front of it.

The page reads top to bottom like an incident file: the ticket, the verdict, then four tabs:
what to do, how each agent reached the answer, the evidence, and the review. Each part lives in
its own module under rca/ui/. The menu also opens the dashboard (rca/ui/dashboard.py), which
counts incidents by status, the learned fixes and, for leads, the team. Each page has its own
address, and `?incident=INC-1234` opens that incident with its latest saved report.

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
    incident,
    learned_view,
    report_view,
    review_view,
    sidebar,
    status_view,
    style,
    team_view,
)
from rca.ui.text import label_safe, local_time, readable, suggested_status

st.set_page_config(page_title="RCA Assistant", page_icon=style.ICON, layout="wide")
style.apply()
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
        INVESTIGATE,
        st.Page(_dashboard, title="Dashboard", icon=":material/bar_chart:", url_path="dashboard"),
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
    team_view.account_box(user)
    new_box = st.sidebar.container()
    team_view.show_saved()
    page.run()
    with new_box:  # filled last, so an incident the page just opened is no longer listed
        team_view.new_assignments(_open_incident)


def _open_incident(incident_id: str) -> None:
    """Go to the incident's own page."""
    sidebar.open_next(incident_id)
    st.switch_page(INVESTIGATE)


def _dashboard() -> None:
    """The dashboard page; picking an incident there opens it."""
    if sidebar.api_ready():
        dashboard.render(_open_incident)


def _learned_fixes() -> None:
    """The learned fixes page."""
    if sidebar.api_ready():
        learned_view.render_page(st.session_state[USER_KEY]["role"] == "lead")


def _investigate() -> None:
    """Pick an incident, analyse it or open its saved report, read the answer, review it."""
    chosen = sidebar.render()
    if chosen is None:
        st.subheader("Choose an incident on the left to start.", anchor=False)
        return
    team_view.mark_seen(chosen, st.session_state[USER_KEY])
    incident.header(readable(chosen))
    team_view.assignment(chosen, st.session_state[USER_KEY])
    run = incident.open_saved(chosen["incident_id"])
    status_view.render(chosen, run)
    finished = incident.analyze_button(chosen["incident_id"], again=run is not None)
    if finished is not None:
        run = st.session_state["run"] = finished
    if run is None:
        st.caption(
            "Analyze incident reads the system logs from around the time this was reported "
            "and explains what went wrong first. It takes about half a minute."
        )
        return
    _run(run)


def _run(run: dict) -> None:
    """Everything about one finished run."""
    st.divider()
    shown = readable(run)
    if run.get("finished_at"):
        st.caption(f"Analysed on {local_time(run['finished_at'])}")
    if not run.get("report"):
        st.error(label_safe(run.get("error") or "The run ended without a report."))
        with st.expander("How it was found"):
            agents.render(shown)
        return
    report_view.verdict(shown)
    # Keyed with fixed labels, so a rerun (choosing a decision, saving it) keeps the open tab.
    fix, found, evidence, review = st.tabs(
        ["What to do", "How it worked this out", "Supporting evidence", "Check the report"],
        key=f"tabs-{run['run_id']}",
    )
    with fix:
        report_view.what_to_do(shown)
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


INVESTIGATE = st.Page(
    _investigate,
    title="Investigate",
    icon=":material/troubleshoot:",
    url_path="investigate",
    default=True,
)
main()
