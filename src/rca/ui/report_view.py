"""The verdict at the top of a run, and the "What to do" tab: fix steps, reasoning, sources.

Every reference ID is shown next to what it is in plain words ("Known issue KI-001 '401 spike
after signing key rotation without overlap', Resolution section"), so nobody has to look an ID up.
"""

import streamlit as st

from rca.ui.style import RISK_COLOURS
from rca.ui.text import (
    agreed_diagnosis,
    category_name,
    confidence_level,
    label_safe,
    plain_reason,
    reference,
    sentence_start,
    split_refs,
)

NO_MODEL_MARK = "Produced without the LLM: "  # how agents/fallback.py records why
NO_LOGS_HEADLINE = "No logs found for this time"
CONFIDENCE_MEANING = {
    "High": "the assistant finds its answer well backed by the evidence, but it can still be "
    "wrong. Look at the evidence before you act.",
    "Medium": "the assistant has some doubt about its answer. Look at the evidence before you act.",
    "Low": "a person must check this before anyone acts. Often it means that no known problem "
    "matched.",
}


def verdict(run: dict) -> None:
    """The cause in plain words, where it started, how sure, and any warnings."""
    report = run["report"]
    no_logs = had_no_logs(run)
    code, started_in, corrected = agreed_diagnosis(run)
    unknown = code == "UNKNOWN"
    with st.container(key="verdict"):
        st.caption("Cause, as corrected by a reviewer" if corrected else "Most likely cause")
        with st.container(key="verdict-cause"):
            st.text(NO_LOGS_HEADLINE if no_logs and not corrected else category_name(code))
        with st.container(key="verdict-summary"):
            st.text(report["summary"])
        if corrected:
            assistant_said = category_name(report["root_cause_category"])
            st.caption(
                label_safe(
                    f"The assistant said: {assistant_said}, starting in "
                    f"{report.get('origin_service') or 'an unknown system'}. The text above is "
                    "its own explanation."
                )
            )
    origin, confidence, category = st.columns(3)
    origin.metric(
        "Where it started",
        started_in or "Not found",
        help="The system where the problem began. Others may have failed because of it.",
    )
    level = confidence_level(float(report["confidence"]), run["review_threshold"])
    confidence.metric(
        "How sure the assistant is",
        level,
        help="Low, Medium or High. The assistant's own estimate, held down when no known problem "
        "matches or the evidence is unclear. It is not a measured chance of being right.",
    )
    if unknown:
        why = "there were no logs to analyse" if no_logs else "no known problem matched"
        category.metric("Type of problem", "Unknown", help=f"Unknown because {why}.")
    else:
        category.metric("Type of problem", category_name(code), help=f"Category code: {code}")
    confidence.caption(f"{level}: {CONFIDENCE_MEANING[level]}")
    _warnings(run)


def _warnings(run: dict) -> None:
    """Anything the reader should know before trusting the report."""
    if run["status"] == "awaiting_review":
        reasons = [plain_reason(reason) for reason in run.get("review_reasons", [])]
        because = "; ".join(reasons) or "see the “Check the report” tab"
        st.warning(
            f"Please have a person check this report before anyone acts on it, because "
            f"{label_safe(because)}."
        )
    if run["report"].get("deterministic"):
        st.info(model_note(run))
    if run.get("used_fallback"):
        st.info("A backup AI model wrote part of this report.")
    if run.get("error"):
        st.error(f"The analysis stopped with an error: {label_safe(run['error'])}")


def had_no_logs(run: dict) -> bool:
    """True when the log analysis of this run read no log lines at all."""
    for step in run.get("steps", []):
        findings = (step.get("output") or {}).get("log_findings")
        if findings is not None:
            return findings.get("total_events", 0) == 0
    return False


def model_note(run: dict) -> str:
    """Why a report was built without the AI model, and where its cause and steps come from."""
    report = run["report"]
    if had_no_logs(run):
        return (
            "The AI model was not used: there were no logs, so there was nothing for it to "
            "reason about. The steps below are standard first checks, not a guess at the cause."
        )
    reason = next(
        (
            step.removeprefix(NO_MODEL_MARK)
            for step in report.get("reasoning_steps", [])
            if step.startswith(NO_MODEL_MARK)
        ),
        "",
    )
    if reason == "no LLM budget":
        first = (
            "The AI model was not used: it is turned off or had no AI requests left for this "
            "analysis."
        )
    else:
        first = "The AI model did not answer, so this report was built by fixed rules."
    if report["root_cause_category"] == "UNKNOWN":
        return f"{first} No known problem matched, so the cause is left as unknown."
    return f"{first} The cause and steps come from the closest matching known problem."


def what_to_do(run: dict) -> None:
    """Fix steps with where, how and check; then how to verify, who to call, and why."""
    report = run["report"]
    references = run.get("references", {})
    st.subheader("Suggested steps to fix it", anchor=False)
    st.caption(
        "For an engineer to carry out, in this order. The assistant only suggests them; it "
        "never changes anything itself."
    )
    if not report.get("recommended_fix"):
        st.text(
            "No steps suggested: this problem is not in the knowledge base yet. Start with "
            "the system where it started."
        )
    for step in report.get("recommended_fix", []):
        _fix_step(step, references, bool(report.get("deterministic")))

    verify_column, escalate_column = st.columns([3, 2])
    with verify_column:
        if report.get("verification_steps"):
            st.subheader("How to confirm it's fixed", anchor=False)
            for check in report["verification_steps"]:
                st.text(f"- {check}")
    with escalate_column:
        st.subheader("Team to contact", anchor=False)
        st.text(report.get("escalate_to") or "Not known")

    st.subheader("Why the assistant thinks this", anchor=False)
    for number, sentence in enumerate(report["reasoning_steps"], start=1):
        text, refs = split_refs(sentence)
        st.text(f"{number}. {text}")
        _sources(refs, references)

    if report.get("alternative_hypotheses"):
        st.subheader("Other possible causes it considered", anchor=False)
        for alternative in report["alternative_hypotheses"]:
            origin = alternative.get("origin_service") or "an unknown system"
            st.text(f"{category_name(alternative['category'])}, starting in {origin}")
            st.text(alternative["statement"])
            _sources(alternative.get("supporting_refs", []), references)


def step_origin(step: dict, deterministic: bool) -> tuple[str, str] | None:
    """The label and colour saying where an unsourced step comes from; None if it has a source.

    A step with a document source shows that document instead (see `_fix_step`).
    """
    if step.get("source_ref"):
        return None
    if deterministic:
        return "Standard first check", "gray"
    return "AI suggestion, not from any document", "orange"


def _fix_step(step: dict, references: dict, deterministic: bool = False) -> None:
    """One step: the action and its risk, where, how, check, and where the step comes from."""
    with st.container(key=f"fix-step-{step['order']}"):
        action_column, risk_column = st.columns([4, 1], vertical_alignment="center")
        with action_column, st.container(key=f"fix-action-{step['order']}"):
            st.text(f"{step['order']}. {step['action']}")
        risk_column.badge(f"{step['risk']} risk", color=RISK_COLOURS.get(step["risk"], "gray"))
        for label, key in (("Where", "where"), ("How", "how"), ("How to check", "check")):
            if step.get(key):
                label_column, value_column = st.columns([1, 9])
                label_column.caption(label)
                value_column.text(sentence_start(step[key]))
        if step.get("source_ref"):
            _sources([step["source_ref"]], references, lead="Taken from")
        origin = step_origin(step, deterministic)
        if origin:
            st.badge(origin[0], color=origin[1])
        if step.get("unsupported"):
            st.badge("Not backed by the evidence: check it carefully", color="red")


def _sources(refs: list[str], references: dict, lead: str = "Source") -> None:
    """The references behind a statement, each in plain words."""
    for ref in refs:
        st.caption(label_safe(f"{lead}: {reference(ref, references)}"))
