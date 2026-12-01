"""The Evidence tab: the log lines, documents and changes behind the report, as tables.

Log lines always include where correlation saw each service fail first, so the engineer sees
real log text even when the report cites only documents. Everything here is untrusted text and
goes into tables, which Streamlit shows as plain text.
"""

import streamlit as st

from rca.ui.api_client import api
from rca.ui.text import clock, ist


def render(run: dict) -> None:
    """Log lines, documents and changes the run relied on, then everything search returned."""
    references = run.get("references", {})
    logs = {ref: info for ref, info in references.items() if info["kind"] == "log"}
    documents = {ref: info for ref, info in references.items() if info["kind"] == "document"}
    changes = {ref: info for ref, info in references.items() if info["kind"] == "change"}

    st.subheader("Log lines", anchor=False)
    st.caption("Masked: emails, card numbers and similar are replaced before storage.")
    if logs:
        rows = sorted(logs.items(), key=lambda item: item[1]["ts"])
        st.dataframe(
            [
                {
                    "time (IST)": clock(info["ts"]),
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
        st.text("No log lines were cited.")

    st.subheader("Documents", anchor=False)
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
        st.text("No document was cited.")

    if changes:
        st.subheader("Changes", anchor=False)
        st.dataframe(
            [
                {
                    "change": info["change_id"],
                    "when": ist(info["ts"]),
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
        with st.expander("Everything the knowledge search returned"):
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
    """Cited lines are fetched from the API as stored, so a quarantined line shows as written."""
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
    if response is not None and response.status_code == 200 and response.json():
        st.dataframe(response.json(), hide_index=True, width="stretch")
