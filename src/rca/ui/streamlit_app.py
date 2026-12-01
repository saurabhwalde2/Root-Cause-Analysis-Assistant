"""Streamlit front end. Talks to the API only (never to the database).

    uv run streamlit run src/rca/ui/streamlit_app.py      (host)
    docker compose up -d ui                               (Docker, http://127.0.0.1:8501)

The page reads top to bottom like an incident file: the ticket, the verdict, then four tabs:
what to do, how each agent reached the answer, the evidence, and the review. Each part lives in
its own module under rca/ui/.

Rendering rule: anything that came from logs, the knowledge base or the model is shown with
st.text, st.code or tables, never as Markdown or HTML, so it cannot render links or images.
Where Streamlit reads Markdown (captions, expander labels, warning and error boxes), such
values are escaped first with `text.label_safe`.
"""

import streamlit as st

from rca.ui import agents, evidence_view, incident, report_view, review_view, sidebar, style
from rca.ui.text import label_safe

st.set_page_config(page_title="RCA Assistant", layout="wide")
style.apply()


def main() -> None:
    """The page: pick an incident, analyse it, read the answer, review it."""
    chosen = sidebar.render()
    if chosen is None:
        st.subheader("Pick an incident in the sidebar to start.", anchor=False)
        return
    incident.header(chosen)
    finished = incident.analyze_button(chosen["incident_id"])
    if finished is not None:
        st.session_state["run"] = finished
    run = st.session_state.get("run")
    if not run or run.get("incident_id") != chosen["incident_id"]:
        st.caption("Analyze reads the logs around the report time and explains what failed first.")
        return
    _run(run)


def _run(run: dict) -> None:
    """Everything about one finished run."""
    st.divider()
    if not run.get("report"):
        st.error(label_safe(run.get("error") or "The run ended without a report."))
        with st.expander("How it was found"):
            agents.render(run)
        return
    report_view.verdict(run)
    # Keyed with fixed labels, so a rerun (choosing a decision, saving it) keeps the open tab.
    fix, found, evidence, review = st.tabs(
        ["What to do", "How it was found", "Evidence", "Review"], key=f"tabs-{run['run_id']}"
    )
    with fix:
        report_view.what_to_do(run)
    with found:
        st.caption(_run_summary(run))
        agents.render(run)
    with evidence:
        evidence_view.render(run)
    with review:
        updated = review_view.render(run)
        if updated is not None:
            st.session_state["run"] = updated
            st.session_state["review_saved"] = True
            st.rerun()
    if st.session_state.pop("review_saved", False):
        st.toast(review_view.saved_message(run))


def _run_summary(run: dict) -> str:
    """Time, model calls and tokens for the whole run, in one line."""
    calls = f"{run['llm_calls']} model call{'s' if run['llm_calls'] != 1 else ''}"
    if run.get("cache_hits"):
        calls += f", {run['cache_hits']} from cache"
    tokens = run["tokens_in"] + run["tokens_out"]
    seconds = (run["latency_ms"] or 0) / 1000
    return f"Took {seconds:.1f} s with {calls} and {tokens:,} tokens. Run {run['run_id']}."


main()
