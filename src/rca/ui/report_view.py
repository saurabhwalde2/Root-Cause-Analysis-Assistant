"""The verdict at the top of a run, and the "What to do" tab: fix steps, reasoning, sources.

Every reference ID is shown next to what it is in plain words ("Known issue KI-001 '401 spike
after signing key rotation without overlap', Resolution section"), so nobody has to look an ID up.
"""

import streamlit as st

from rca.ui.style import RISK_COLOURS
from rca.ui.text import category_name, label_safe, reference, sentence_start, split_refs

REVIEW_THRESHOLD = 0.6  # the API sends a report below this confidence to review


def verdict(run: dict) -> None:
    """The cause in plain words, where it started, how sure, and any warnings."""
    report = run["report"]
    with st.container(key="verdict"):
        st.caption("Most likely cause")
        with st.container(key="verdict-cause"):
            st.text(category_name(report["root_cause_category"]))
        with st.container(key="verdict-summary"):
            st.text(report["summary"])
    origin, confidence, category = st.columns(3)
    origin.metric("Started in", report.get("origin_service") or "not found")
    confidence.metric("Confidence", f"{report['confidence']:.0%}")
    category.metric("Category", report["root_cause_category"])
    confidence.progress(min(max(float(report["confidence"]), 0.0), 1.0))
    confidence.caption(f"Below {REVIEW_THRESHOLD:.0%} a person must review the report.")
    _warnings(run)


def _warnings(run: dict) -> None:
    """Anything the reader should know before trusting the report."""
    if run["status"] == "awaiting_review":
        reasons = "; ".join(run.get("review_reasons", [])) or "see the Review tab"
        st.warning(f"Needs your review before anyone acts on it. Why: {label_safe(reasons)}.")
    if run["report"].get("deterministic"):
        st.info("Built without the model: the cause comes from the best matching document.")
    if run.get("used_fallback"):
        st.info("The backup model answered at least one step.")
    if run.get("error"):
        st.error(f"The run ended with an error: {label_safe(run['error'])}")


def what_to_do(run: dict) -> None:
    """Fix steps with where, how and check; then how to verify, who to call, and why."""
    report = run["report"]
    references = run.get("references", {})
    st.subheader("Fix steps", anchor=False)
    st.caption("Suggestions for an engineer, in order. The assistant never runs them.")
    if not report.get("recommended_fix"):
        st.text("No fix steps: no document describes this problem. Start from the origin service.")
    for step in report.get("recommended_fix", []):
        _fix_step(step, references)

    verify_column, escalate_column = st.columns([3, 2])
    with verify_column:
        st.subheader("How to tell it worked", anchor=False)
        for check in report.get("verification_steps", []):
            st.text(f"- {check}")
    with escalate_column:
        st.subheader("Who owns it", anchor=False)
        st.text(report.get("escalate_to") or "Not known")

    st.subheader("Why this cause", anchor=False)
    for number, sentence in enumerate(report["reasoning_steps"], start=1):
        text, refs = split_refs(sentence)
        st.text(f"{number}. {text}")
        _sources(refs, references)

    if report.get("alternative_hypotheses"):
        st.subheader("Also considered", anchor=False)
        for alternative in report["alternative_hypotheses"]:
            origin = alternative.get("origin_service") or "an unknown service"
            st.text(f"{category_name(alternative['category'])}, starting in {origin}")
            st.text(alternative["statement"])
            _sources(alternative.get("supporting_refs", []), references)


def _fix_step(step: dict, references: dict) -> None:
    """One step: the action and its risk, then where, how, check and the document it is from."""
    with st.container(key=f"fix-step-{step['order']}"):
        action_column, risk_column = st.columns([6, 1], vertical_alignment="center")
        with action_column, st.container(key=f"fix-action-{step['order']}"):
            st.text(f"{step['order']}. {step['action']}")
        risk_column.badge(f"{step['risk']} risk", color=RISK_COLOURS.get(step["risk"], "gray"))
        for label, key in (("Where", "where"), ("How", "how"), ("Check", "check")):
            if step.get(key):
                label_column, value_column = st.columns([1, 9])
                label_column.caption(label)
                value_column.text(sentence_start(step[key]))
        if step.get("source_ref"):
            _sources([step["source_ref"]], references, lead="From")


def _sources(refs: list[str], references: dict, lead: str = "Based on") -> None:
    """The references behind a statement, each in plain words."""
    for ref in refs:
        st.caption(label_safe(f"{lead}: {reference(ref, references)}"))
