"""The Evidence tab: the log lines, documents and changes behind the report, as tables.

Log lines always include where correlation saw each service fail first, so the engineer sees
real log text even when the report cites only documents. Everything here is untrusted text and
goes into tables, which Streamlit shows as plain text.
"""

import streamlit as st

from rca.ui.api_client import api
from rca.ui.text import ZONE_LABEL, clock, plural, short_time

WRAPPED_ROW = 76  # pixels: high enough that Streamlit wraps long text, up to three lines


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
                    f"Time ({ZONE_LABEL})": clock(info["ts"]),
                    "Service": info["service"],
                    "Level": info["level"],
                    "Code": info["code"] or "",
                    "Message": info["message"],
                    "Line": ref,
                }
                for ref, info in rows
            ],
            hide_index=True,
            width="stretch",
            row_height=WRAPPED_ROW,
        )
    else:
        st.text("The report does not point to any log lines.")

    st.subheader("Known problems and guides it used", anchor=False)
    if documents:
        st.dataframe(
            [
                {
                    "Document": info["doc_id"],
                    "Type": info["doc_type"],
                    "Title": info["title"],
                    "Section": info.get("section") or "",
                    "Text": info.get("text") or "",
                }
                for info in documents.values()
            ],
            hide_index=True,
            width="stretch",
            row_height=WRAPPED_ROW,
        )
    else:
        st.text("The report does not point to any known problem or guide.")

    if changes:
        st.subheader("Recent changes to the systems", anchor=False)
        st.dataframe(
            [
                {
                    "Change": info["change_id"],
                    f"When ({ZONE_LABEL})": short_time(info["ts"]),
                    "Service": info["service"],
                    "Type": info["change_type"].replace("_", " "),
                    "Related": "likely" if info["relevance"] == "high" else "probably not",
                    "Summary": info["summary"],
                }
                for info in changes.values()
            ],
            hide_index=True,
            width="stretch",
            row_height=WRAPPED_ROW,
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
                        "Passage": hit["chunk_id"],
                        "Title": hit["title"],
                        "Similarity": round(hit["cosine"], 3),
                        "Exact code": hit["code_match"],
                        "Text": hit["content"],
                    }
                    for hit in knowledge["hits"]
                ],
                hide_index=True,
                width="stretch",
                row_height=WRAPPED_ROW,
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
        f"{plural(flagged, 'log line')} in this window looked like instructions to the model, so "
        "the model did not see them. People see them as stored."
    )
    if response is None or response.status_code != 200:
        st.text("The lines could not be loaded just now.")
        return
    lines = response.json()
    hidden = [
        {
            key.replace("_", " ").capitalize(): value
            for key, value in line.items()
            if key != "quarantined"
        }
        for line in lines
        if line.get("quarantined")
    ]
    if hidden:
        st.dataframe(hidden, hide_index=True, width="stretch", row_height=WRAPPED_ROW)
    else:
        st.text("The lines are listed only for analyses run after 2026-12-17; analyse it again.")
