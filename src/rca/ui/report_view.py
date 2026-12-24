"""The verdict at the top of a run, and the "What to do" tab: fix steps, reasoning, sources.

Every reference ID is shown next to what it is in plain words ("Known issue KI-001 '401 spike
after signing key rotation without overlap', Resolution section"), so nobody has to look an ID up.
"""

from collections.abc import Callable

import streamlit as st

from rca.ui.agents import AGENT_NAMES
from rca.ui.style import RISK_COLOURS, bullets, label
from rca.ui.text import (
    agreed_diagnosis,
    category_name,
    confidence_level,
    label_safe,
    local_time,
    plain_reason,
    reference,
    sentence_start,
    short_time,
    split_refs,
    system_name,
)

NO_MODEL_MARK = "Produced without the LLM: "  # how agents/fallback.py records why
SWITCH_REASONS = {  # rca.schemas.llm.SwitchReason in plain words, after the model's name
    "daily_quota": "had no requests left today",
    "rate_limit": "was getting too many requests",
    "timeout": "took too long to answer",
    "server_error": "had a fault or could not be reached",
    "rejected": "refused the request (often a wrong key)",
    "model_gone": "is no longer offered",
    "paused": "had failed several times and is being left alone for a few minutes",
    "no_time": "could not be asked in the time left",
    "bad_answer": "gave an answer the app could not read",
    "prompt_too_large": "cannot take this much text",
    "no_tokens": "was not asked: this analysis had used up its share of text",
}
NO_LOGS_HEADLINE = "No logs found for this time"
CONFIDENCE_MEANING = {
    "High": "This is its own estimate, so it can still be wrong. Look at the evidence before you "
    "act.",
    "Medium": "It has some doubt about its answer. Look at the evidence before you act.",
}


def verdict(run: dict, open_review: Callable[[], None]) -> None:
    """The cause in plain words, where it started, how sure, and any warnings.

    `open_review` is called when the button in the notice about a needed review is pressed.
    """
    report = run["report"]
    no_logs = had_no_logs(run)
    code, started_in, corrected = agreed_diagnosis(run)
    _review_notice(run, open_review)
    with st.container(key="verdict"):
        heading = "Cause, as corrected by a reviewer" if corrected else "Most likely cause"
        when = run.get("finished_at")
        st.caption(
            f"{heading} · analysed {short_time(when)}" if when else heading,
            help=local_time(when) or None,
        )
        with st.container(key="verdict-cause"):
            st.text(NO_LOGS_HEADLINE if no_logs and not corrected else category_name(code))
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
    level = confidence_level(float(report["confidence"]), run["review_threshold"])
    origin, confidence = st.columns([1, 2])
    origin.metric("Where it started", system_name(started_in) if started_in else "Not found")
    confidence.metric("How sure the assistant is", level)
    confidence.caption(
        label_safe(f"Because {low_reason(run)}.") if level == "Low" else CONFIDENCE_MEANING[level]
    )
    _warnings(run)


def low_reason(run: dict) -> str:
    """Why this report's confidence is Low, from what its own steps found.

    The order follows the limits in agents/solution.py and agents/verifier.py.
    """
    if had_no_logs(run):
        return "there were no logs to read"
    found: dict = {}
    for step in run.get("steps", []):
        found |= step.get("output") or {}
    knowledge = found.get("knowledge") or {}
    code = knowledge.get("origin_code")
    if knowledge.get("relevant") is False:
        return "no known problem matched"
    if code and not knowledge.get("origin_code_known"):
        return f"no known problem mentions the first error, {code}"
    if (found.get("correlation") or {}).get("pattern") in ("multiple_independent", "unclear"):
        return "it is unclear where the failure started"
    verification = found.get("verification") or {}
    if verification.get("unsupported_claims") or verification.get("invalid_refs"):
        return "the fact check found something the evidence does not back up"
    if run["report"].get("deterministic"):
        return "fixed rules wrote this report, not the AI model"
    if run["report"].get("root_cause_category") == "UNKNOWN":
        return "it could not name the cause"
    return "it has doubts about its own answer"


def _review_notice(run: dict, open_review: Callable[[], None]) -> None:
    """The one place that says a person must check the report, why, and where."""
    if run["status"] != "awaiting_review":
        return
    with st.container(border=True, key="review-notice"):
        words, button = st.columns([3, 1], vertical_alignment="center")
        with words:
            with st.container(key="review-notice-title"):
                st.text("A person needs to check this report before anyone acts on it")
            reasons = [
                sentence_start(plain_reason(reason)) for reason in run.get("review_reasons", [])
            ]
            bullets(reasons or ["The assistant asked for a person to check it"], "review")
        button.button("Review report", on_click=open_review, width="stretch")


def _warnings(run: dict) -> None:
    """Anything else the reader should know before trusting the report."""
    for fix in run.get("withdrawn_fixes", []):
        if fix.get("replaced_by"):
            st.info(
                label_safe(
                    f"{fix['doc_id']}, which this report uses, has had a newer version since "
                    f"{local_time(fix['withdrawn_at'])}: {fix['replaced_by']}. Read that one "
                    "before you follow steps taken from the old one."
                )
            )
            continue
        st.warning(
            label_safe(
                f"{fix['doc_id']}, a learned fix this report uses, was withdrawn on "
                f"{local_time(fix['withdrawn_at'])} because it turned out to be wrong. Do not "
                "follow steps taken from it."
            )
        )
    if run["report"].get("deterministic"):
        st.info(model_note(run))
    if run.get("used_fallback"):
        st.info("A backup AI model wrote part of this report.")
    switches = switch_notes(run)
    if switches:
        with st.expander("Why the AI model changed"):
            bullets(switches, "switches")
    if run.get("error"):
        st.error(f"The analysis stopped with an error: {label_safe(run['error'])}")


def switch_notes(run: dict) -> list[str]:
    """One sentence per AI model that gave no answer: at which step, why, and who was asked next."""
    notes = []
    for step in run.get("steps", []):
        for switch in (step.get("output") or {}).get("model_switches", []):
            reason = SWITCH_REASONS.get(switch["reason"], "gave no answer")
            then = (
                f"{switch['to_model']} was asked next"
                if switch["to_model"]
                else "no other AI model was left to ask"
            )
            name = AGENT_NAMES.get(step["agent"], step["agent"])
            notes.append(f"{name}: {switch['from_model']} {reason}; {then}.")
    return list(dict.fromkeys(notes))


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
        start = " Start with the system where it started." if agreed_diagnosis(run)[1] else ""
        st.text(f"No steps suggested: this problem is not in the knowledge base yet.{start}")
    for step in report.get("recommended_fix", []):
        _fix_step(step, references, bool(report.get("deterministic")))

    verify_column, escalate_column = st.columns([3, 2])
    with verify_column:
        if report.get("verification_steps"):
            st.subheader("How to confirm it's fixed", anchor=False)
            bullets(report["verification_steps"], "verify")
    with escalate_column:
        st.subheader("Team to contact", anchor=False)
        st.text(report.get("escalate_to") or "Not known")

    st.subheader("Why the assistant thinks this", anchor=False)
    # Why the model was not used is said above the tabs, in plain words (`model_note`).
    reasoning = [step for step in report["reasoning_steps"] if not step.startswith(NO_MODEL_MARK)]
    for number, sentence in enumerate(reasoning, start=1):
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
        with st.container(key=f"fix-action-{step['order']}", horizontal=True):
            st.text(f"{step['order']}. {step['action']}", width="stretch")
            risk = step["risk"]
            st.badge(f"{risk.capitalize()} risk", color=RISK_COLOURS.get(risk, "gray"))
        for name, key in (("Where", "where"), ("How", "how"), ("How to check", "check")):
            if step.get(key):
                label_column, value_column = st.columns([1, 7])
                with label_column:
                    label(name)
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
