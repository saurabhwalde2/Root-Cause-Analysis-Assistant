"""One panel per agent, in the order they ran: what each one looked at and what it concluded.

Each agent is shown as a specialist reporting back. The panel title is its finding in one line;
inside are what it checked, what it found, and the cost (time, model calls, tools). Values from
logs, documents or the model are shown with st.text or tables, never as Markdown.
"""

from collections.abc import Callable

import streamlit as st

from rca.schemas.findings import LogFindings
from rca.ui.style import bullets
from rca.ui.text import (
    PATTERN_NAMES,
    ZONE_LABEL,
    category_name,
    clock,
    label_safe,
    plural,
    reference,
    sentence_start,
)

AGENT_NAMES = {
    "intake_guard": "Read the ticket",
    "log_analysis": "Read the logs",
    "error_correlation": "Found where it failed first",
    "cascade_analyzer": "Traced how it spread",
    "change_analyzer": "Looked for recent changes",
    "knowledge_search": "Searched known problems",
    "expand_search": "Searched again, more widely",
    "solution": "Wrote the report",
    "verifier": "Checked the report against the evidence",
    "web_search": "Searched the web",
    "human_review": "A person checked it",
    "finalize": "Finished",
}
STATUS_NOTES = {
    "fallback": "Done without the AI model, using fixed rules.",
    "skipped": "Not needed this time.",
    "error": "This step hit an error; the rest carried on.",
}
CUT_OFF = "interrupted by restart"  # the API's error for a step whose process died


def render(run: dict) -> None:
    """Every agent step of the run on one timeline, in order; each opens to its details."""
    references = run.get("references", {})
    with st.container(key="timeline", gap="xxsmall"):
        for step in run["steps"]:
            name = AGENT_NAMES.get(step["agent"], step["agent"])
            finding, body = _describe(step, references)
            with st.expander(f"**{label_safe(name)}**: {label_safe(finding)}"):
                body()
                _cost(step)


def _describe(step: dict, references: dict) -> tuple[str, Callable[[], None]]:
    """The one-line finding for the panel title, and a function that draws the panel body."""
    output = step.get("output") or {}
    for key, describer in DESCRIBERS.items():
        if key in output:
            return describer(output[key], references)
    if step["agent"] == "intake_guard":
        return "chose the time window of logs to read", lambda: st.text(
            "Checked the ticket's fields and set the time window to read: 30 minutes before the "
            "report to 10 minutes after."
        )
    if step["agent"] == "human_review":
        return "recorded the reviewer's decision", lambda: st.text(
            "The run waited here for a person to approve, correct or reject the report."
        )
    if step.get("error") == CUT_OFF:
        return "was cut off", lambda: st.text(
            "The program stopped during this step, so its result was lost."
        )
    return "done", lambda: None


# --------------------------------------------------------------------------- per agent
def _log_findings(findings: dict, _: dict) -> tuple[str, Callable[[], None]]:
    """Log analyst: volume, error groups, slow services, quarantined lines."""
    clusters = sorted(findings["clusters"], key=lambda cluster: -cluster["count"])
    finding = (
        f"{plural(findings['total_events'], 'log line')}, "
        f"{plural(findings['error_events'], 'error')} in {plural(len(clusters), 'group')}"
    )

    def body() -> None:
        """Groups of warnings and errors, slow services, and the model's notes."""
        st.caption("Checked")
        st.text(
            f"Every log line from {clock(findings['window_start'])} to "
            f"{clock(findings['window_end'])} {ZONE_LABEL}, grouped by service and error code."
        )
        if LogFindings.model_validate(findings).outside_window():
            st.text("Also the lines added to this incident by hand, which have other times.")
        st.caption("Found")
        if clusters:
            st.dataframe(
                [
                    {
                        "Service": cluster["service"],
                        "Code": cluster["error_code"] or "",
                        "Lines": cluster["count"],
                        "First": clock(cluster["first_seen"]),
                        "Example": cluster["sample_message"],
                    }
                    for cluster in clusters
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.text("No warnings or errors in the window.")
        for shift in findings.get("latency_shifts", []):
            st.text(
                f"{shift['service']} became slow: p95 {shift['window_p95_ms']} ms against a usual "
                f"{shift['baseline_p95_ms']} ms."
            )
        if findings.get("injection_flags"):
            st.warning(
                f"{plural(findings['injection_flags'], 'log line')} looked like instructions to "
                "the model and were hidden from it (still shown to you in Evidence)."
            )
        if findings.get("observations"):
            st.caption("Notes from the model")
            bullets(findings["observations"], "notes")

    return finding, body


def _correlation(report: dict, references: dict) -> tuple[str, Callable[[], None]]:
    """Correlation analyst: where the failure started, and the first failure per service."""
    origin = report.get("origin_service")
    traces = report.get("traces_examined", 0)
    if origin and traces:
        finding = f"the failure starts at {origin}"
    elif origin:
        finding = f"no request failed; {origin} logged the problem"
    else:
        finding = "found no failing service"

    def body() -> None:
        """How the origin was found, and the timeline of first failures."""
        st.caption("Checked")
        st.text(
            f"Followed {plural(traces, 'failing request')} through the services they called, "
            "to see where each one failed first. The service that shouts loudest is often not "
            "the one at fault."
        )
        st.caption("Found")
        if origin and traces:
            st.text(
                f"{origin} fails first in {report['origin_share']:.0%} of them. Pattern: "
                f"{PATTERN_NAMES.get(report['pattern'], report['pattern'])}."
            )
        elif origin:
            st.text(f"No request failed, but {origin} logged errors on its own.")
        else:
            st.text("No request failed and no service logged an error code in the window.")
        if report.get("timeline"):
            st.caption("First failure in each service")
            with st.container(key="log-lines"):
                for entry in report["timeline"][:8]:
                    message = references.get(entry["ref_id"], {}).get("message", "")
                    st.text(
                        f"{clock(entry['ts'])}  {entry['service']}  {entry['signal']}  {message}"
                    )

    return finding, body


def _cascade(cascade: dict, _: dict) -> tuple[str, Callable[[], None]]:
    """Cascade analyst: the chain the failure travelled along."""
    chain = cascade.get("chain", [])
    finding = f"through {plural(len(chain), 'service')}"

    def body() -> None:
        """The chain from origin to edge, and every service hit."""
        st.caption("Checked")
        st.text("Which services failed, and in what order the failure reached them.")
        st.caption("Found")
        st.text(" → ".join(chain) if chain else "No chain: the failure did not spread.")
        if cascade.get("blast_radius"):
            st.text("Services affected: " + ", ".join(cascade["blast_radius"]))

    return finding, body


def _change(change: dict, _: dict) -> tuple[str, Callable[[], None]]:
    """Change analyst: deploys and config changes shortly before the first error."""
    candidates = change.get("candidates", [])
    top = change.get("top")
    if top and top["relevance"] == "high":
        finding = f"{top['change_id']} changed {top['service']} just before the errors"
    elif candidates:
        finding = f"found {plural(len(candidates), 'change')}, none on the failing service"
    else:
        finding = "found no recent change"

    def body() -> None:
        """Each change, how long before the first error, and whether it matters."""
        st.caption("Checked")
        st.text(
            "Deploys, configuration changes, flags and key rotations shortly before the errors."
        )
        st.caption("Found")
        if not candidates:
            st.text("No change in the lookback window.")
        for candidate in candidates:
            relevance = (
                "on the failing service: likely related"
                if candidate["relevance"] == "high"
                else "on another service: probably unrelated"
            )
            st.text(
                f"{candidate['change_id']}, {candidate['change_type'].replace('_', ' ')} on "
                f"{candidate['service']}, {candidate['minutes_before_first_error']:.0f} min "
                f"before the first error ({relevance}). {candidate['summary']}"
            )

    return finding, body


def _knowledge(knowledge: dict, references: dict) -> tuple[str, Callable[[], None]]:
    """Knowledge search: what it searched for and the best documents."""
    hits = knowledge.get("hits", [])
    best = next((hit for hit in hits if hit.get("category")), None)
    if best and knowledge.get("relevant"):
        finding = f"matched {best['doc_id']}"
    else:
        finding = "found no document that fits"

    def body() -> None:
        """The query, the documents found, and why they count as relevant or not."""
        st.caption("Checked")
        codes = ", ".join(knowledge.get("query_codes", [])) or "no error codes"
        st.text(
            f"Searched the known issues, postmortems and runbooks for {codes} and the ticket's "
            "words, by meaning, by keyword and by exact error code."
        )
        st.caption("Found")
        seen: set[str] = set()
        for hit in hits:
            if hit["doc_id"] in seen:
                continue
            seen.add(hit["doc_id"])
            how = "exact error code" if hit.get("code_match") else f"similarity {hit['cosine']:.2f}"
            st.text(f"{reference('kb:' + hit['chunk_id'], references)} ({how})")
        if not knowledge.get("relevant"):
            st.text("None of them is close enough to name a cause, so the report says UNKNOWN.")
        if knowledge.get("origin_code") and not knowledge.get("origin_code_known"):
            st.text(
                f"The error the failure starts with, {knowledge['origin_code']}, is in no document."
            )

    return finding, body


def _report(report: dict, _: dict) -> tuple[str, Callable[[], None]]:
    """Report writer: the cause it settled on and how."""
    how = "from the evidence alone" if report.get("deterministic") else "with the model"
    finding = f"named {category_name(report['root_cause_category']).lower()} ({how})"

    def body() -> None:
        """What the report rests on."""
        st.text(
            "Wrote the report from the findings above"
            + (
                ", without the model: the category comes from the best matching document."
                if report.get("deterministic")
                else ". The model may only cite evidence it was shown."
            )
        )

    return finding, body


def _verification(result: dict, references: dict) -> tuple[str, Callable[[], None]]:
    """Fact checker: citations, grounding and unsupported claims."""
    verdicts = {
        "ok": "every claim checks out" if result.get("llm_checked") else "the citations check out",
        "revise": "asked for a rewrite",
        "needs_human": "wants a person to check",
    }
    finding = verdicts.get(result["verdict"], result["verdict"])

    def body() -> None:
        """Each check and its outcome."""
        st.caption("Checked")
        st.text(
            "That every cited reference was really retrieved, that the cause is backed by a "
            "document, and"
            + (" that no claim goes beyond the evidence." if result.get("llm_checked") else ".")
        )
        st.caption("Found")
        if result.get("invalid_refs"):
            st.text("Citations that were never retrieved: " + ", ".join(result["invalid_refs"]))
        if not result.get("category_grounded", True):
            st.text("The cause is not backed by any retrieved document.")
        for claim in result.get("unsupported_claims", []):
            st.text(f"Unsupported: {claim}")
        if result["verdict"] == "ok":
            st.text("Nothing to fix.")
        if not result.get("llm_checked"):
            st.text("The AI check of each claim did not run.")

    return finding, body


def _web(found: dict, _: dict) -> tuple[str, Callable[[], None]]:
    """Web search: what was sent, and whether anything useful came back."""
    finding = {
        "suggested": "found a possible solution (see What to do)",
        "nothing_useful": "found nothing useful",
        "failed": "could not search",
    }[found["outcome"]]

    def body() -> None:
        """The words sent, and the reason if the search failed."""
        st.caption("Checked")
        st.text(f"Searched for: {found['query']}" if found["query"] else "Nothing was sent.")
        if found["problem"]:
            st.caption("Found")
            st.text(sentence_start(found["problem"]) + ".")

    return finding, body


DESCRIBERS: dict[str, Callable[[dict, dict], tuple[str, Callable[[], None]]]] = {
    "log_findings": _log_findings,
    "correlation": _correlation,
    "cascade": _cascade,
    "change": _change,
    "knowledge": _knowledge,
    "report": _report,
    "verification": _verification,
    "web_suggestion": _web,
}


def _cost(step: dict) -> None:
    """Time, model calls and tool calls, and anything unusual about the step."""
    parts = [f"{(step['duration_ms'] or 0) / 1000:.1f} s"]
    if step["llm_calls"]:
        parts.append(plural(step["llm_calls"], "model call"))
    if step["tool_calls"]:
        parts.append(plural(step["tool_calls"], "tool call"))
    if step.get("reason"):
        parts.append(f"ran because: {step['reason']}")
    st.caption(label_safe(", ".join(parts)))
    if step["status"] in STATUS_NOTES and step.get("error") != CUT_OFF:
        note = STATUS_NOTES[step["status"]]
        st.text(note + (f" {step['error']}" if step.get("error") else ""))
