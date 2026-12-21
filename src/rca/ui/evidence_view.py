"""The Evidence tab: the log lines, documents and changes behind the report, as tables.

Log lines always include where correlation saw each service fail first, so the engineer sees
real log text even when the report cites only documents. Everything here is untrusted text and
goes into tables, which Streamlit shows as plain text.
"""

import streamlit as st

from rca.ui.api_client import api
from rca.ui.text import ZONE_LABEL, clock, local_time


def render(run: dict) -> None:
    """Log lines, documents and changes the run relied on, then everything search returned."""
    references = run.get("references", {})
    logs = {ref: info for ref, info in references.items() if info["kind"] == "log"}
    documents = {ref: info for ref, info in references.items() if info["kind"] == "document"}
    changes = {ref: info for ref, info in references.items() if info["kind"] == "change"}

    st.subheader("System log lines it relied on", anchor=False)
    st.caption(
        "Logs are the messages systems write as they run. Personal details such as emails and "
        "card numbers are hidden."
    )
    if logs:
        rows = sorted(logs.items(), key=lambda item: item[1]["ts"])
        st.dataframe(
            [
                {
                    f"time ({ZONE_LABEL})": clock(info["ts"]),
                    "service": info["service"],
                    "level": info["level"],
                    "code": info["code"] or "",
                    "message": info["message"],
                    "line": ref,
                }
                for ref, info in rows
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.text("The report does not point to any log lines.")

    st.subheader("Known problems and guides it used", anchor=False)
    if documents:
        st.dataframe(
            [
                {
                    "document": info["doc_id"],
                    "type": info["doc_type"],
                    "title": info["title"],
                    "section": info.get("section") or "",
                    "text": info.get("text") or "",
                }
                for info in documents.values()
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.text("The report does not point to any known problem or guide.")

    if changes:
        st.subheader("Recent changes to the systems", anchor=False)
        st.dataframe(
            [
                {
                    "change": info["change_id"],
                    "when": local_time(info["ts"]),
                    "service": info["service"],
                    "type": info["change_type"].replace("_", " "),
                    "related": "likely" if info["relevance"] == "high" else "probably not",
                    "summary": info["summary"],
                }
                for info in changes.values()
            ],
            hide_index=True,
            width="stretch",
        )

    _search_results(run)
    _quarantined(run)


def _search_results(run: dict) -> None:
    """Everything knowledge search returned, for the curious."""
    for step in run["steps"]:
        knowledge = (step.get("output") or {}).get("knowledge")
        if not knowledge:
            continue
        with st.expander("Everything the search found"):
            st.text(f"Search text: {knowledge['query_text']}")
            st.dataframe(
                [
                    {
                        "chunk": hit["chunk_id"],
                        "title": hit["title"],
                        "similarity": round(hit["cosine"], 3),
                        "exact code": hit["code_match"],
                        "text": hit["content"],
                    }
                    for hit in knowledge["hits"]
                ],
                hide_index=True,
                width="stretch",
            )


def _quarantined(run: dict) -> None:
    """The lines hidden from the model, fetched from the API as stored, so they show as written."""
    flagged = sum(
        ((step.get("output") or {}).get("log_findings") or {}).get("injection_flags", 0)
        for step in run["steps"]
    )
    if not flagged:
        return
    response = api("GET", f"/runs/{run['run_id']}/evidence")
    st.caption(
        f"{flagged} log line(s) in this window looked like instructions to the model. They were "
        "hidden from it; humans see them as stored."
    )
    if response is None or response.status_code != 200:
        st.text("The lines could not be loaded just now.")
        return
    lines = response.json()
    hidden = [
        {key: value for key, value in line.items() if key != "quarantined"}
        for line in lines
        if line.get("quarantined")
    ]
    if hidden:
        st.dataframe(hidden, hide_index=True, width="stretch")
    else:
        st.text("The lines are listed only for analyses run after 2026-12-17; analyse it again.")
