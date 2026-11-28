"""Streamlit front end. Talks to the API only (never to the database).

    uv run streamlit run src/rca/ui/streamlit_app.py      (host)
    docker compose up -d ui                               (Docker, http://127.0.0.1:8501)

Rendering rule: anything that came from logs, the knowledge base or the model is shown with
st.text / st.code / tables, never as Markdown, so it cannot render links or images.
"""

import os
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import streamlit as st

from rca.taxonomy import RootCauseCategory, ServiceId  # plain enums, no database access

API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
IST = ZoneInfo("Asia/Kolkata")
CATEGORIES = [category.value for category in RootCauseCategory]
SERVICES = [service.value for service in ServiceId]
SEVERITIES = ["SEV1", "SEV2", "SEV3", "SEV4"]
POLL_SECONDS = 0.8
MAX_POLLS = 400  # about five minutes, longer than the run deadline
RUN_STATUS_LABELS = {
    "completed": "Done",
    "awaiting_review": "Done: waiting for your review",
    "failed": "Failed",
}

st.set_page_config(page_title="RCA Assistant", layout="wide")
st.markdown(
    """<style>
    .block-container {padding-top: 1.6rem; max-width: 1250px;}
    div[data-testid="stMetricValue"] {font-size: 1.35rem;}
    .small-note {color: #6b7280; font-size: 0.85rem;}
    </style>""",
    unsafe_allow_html=True,  # static CSS only; never used for data
)


# --------------------------------------------------------------------------- API helpers
def api(method: str, path: str, **kwargs) -> httpx.Response | None:
    """Call the API; None if it cannot be reached."""
    try:
        return httpx.request(method, f"{API}{path}", timeout=15, **kwargs)
    except httpx.HTTPError:
        return None


def error_message(response: httpx.Response | None, default: str) -> str:
    if response is None:
        return "API down"
    return response.json().get("error", default)


def ist(value: str | None) -> str:
    """An ISO timestamp from the API, shown in India time."""
    if not value:
        return ""
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment.astimezone(IST).strftime("%d %b %H:%M:%S IST")


# --------------------------------------------------------------------------- sidebar
def sidebar() -> str | None:
    """Health, quota and the incident picker; returns the chosen incident ID."""
    st.sidebar.title("RCA Assistant")
    health_response = api("GET", "/health")
    if health_response is None:
        st.sidebar.error(f"API not reachable at {API}")
        st.stop()
    health = health_response.json()
    st.sidebar.caption(
        f"API {'ok' if health.get('db') else 'degraded'} · LLM "
        f"{'on' if health.get('llm') else 'off (deterministic reports)'}"
    )
    show_quota()

    response = api("GET", "/incidents")
    incidents = response.json() if response is not None and response.status_code == 200 else []
    if not incidents:
        st.sidebar.info("No incidents loaded. Run the seed job first.")
        return None
    labels = {
        f"{item['incident_id']} · {item['severity']} · {item['title']}": item["incident_id"]
        for item in incidents
    }
    choice = st.sidebar.selectbox("Incident", list(labels), index=0)
    with st.sidebar.expander("New incident"):
        new_incident_form()
    return labels[choice]


def show_quota() -> None:
    response = api("GET", "/quota")
    if response is None or response.status_code != 200:
        return
    quota = response.json()
    left = min(quota["left"].values()) if quota["left"] else 0
    st.sidebar.caption(f"LLM requests left today: {left} · resets {quota['resets_at_ist']}")
    if quota["llm_enabled"] and left == 0:
        st.sidebar.warning("LLM quota reached: showing evidence-only analysis")


def new_incident_form() -> None:
    with st.form("custom", clear_on_submit=True):
        incident_id = st.text_input("Incident ID", placeholder="INC-5001")
        title = st.text_input("Title")
        symptom = st.text_area("What are users seeing?")
        severity = st.selectbox("Severity", SEVERITIES, index=1)
        reported_at = st.text_input(
            "Reported at (UTC, ISO)", value=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        affected = st.multiselect("Affected services", SERVICES)
        if st.form_submit_button("Create"):
            incident = {
                "incident_id": incident_id,
                "title": title,
                "symptom": symptom,
                "severity": severity,
                "reported_at": reported_at,
                "affected_services": affected,
            }
            response = api("POST", "/incidents", json=incident)
            if response is not None and response.status_code == 201:
                st.success(f"{incident_id} created")
            else:
                st.error(error_message(response, "could not create"))


# --------------------------------------------------------------------------- run views
def trace_table(run: dict) -> None:
    rows = [
        {
            "agent": step["agent"],
            "status": step["status"],
            "why it ran": step["reason"] or "",
            "ms": step["duration_ms"],
            "LLM calls": step["llm_calls"],
            "tool calls": step["tool_calls"],
            "refused": step["refused_tools"],
            "notes": step["error"] or "",
        }
        for step in run["steps"]
    ]
    st.dataframe(rows, hide_index=True, width="stretch")


def warnings(run: dict) -> None:
    messages = []
    for step in run["steps"]:
        log_findings = (step.get("output") or {}).get("log_findings") or {}
        flagged = log_findings.get("injection_flags", 0)
        if flagged:
            messages.append(f"{flagged} log line(s) quarantined as possible prompt injection")
    if run.get("used_fallback"):
        messages.append("Fallback model used for at least one step")
    if (run.get("report") or {}).get("deterministic"):
        messages.append("Deterministic report: produced without the LLM")
    if run.get("error"):
        messages.append(f"Run error: {run['error']}")
    for message in messages:
        st.warning(message)


def report_card(run: dict) -> None:
    report = run["report"]
    category_column, origin_column, confidence_column = st.columns([1.3, 1.1, 1])
    category_column.metric("Root cause", report["root_cause_category"])
    origin_column.metric("Origin service", report.get("origin_service") or "unknown")
    confidence_column.metric("Confidence", f"{report['confidence']:.2f}")
    st.progress(min(max(float(report["confidence"]), 0.0), 1.0))

    st.subheader("Summary")
    st.text(report["summary"])
    st.subheader("Reasoning")
    for number, step in enumerate(report["reasoning_steps"], start=1):
        st.text(f"{number}. {step}")
    if report.get("evidence_refs"):
        st.caption("Cited evidence")
        st.code("  ".join(report["evidence_refs"]), language=None)

    fix_column, verify_column = st.columns(2)
    with fix_column:
        st.subheader("Recommended fix")
        for fix in report.get("recommended_fix", []):
            st.text(f"{fix['order']}. [{fix['risk']} risk] {fix['action']}")
        st.caption("Suggestions for an engineer. The assistant never runs them.")
    with verify_column:
        st.subheader("Verify the fix")
        for check in report.get("verification_steps", []):
            st.text(f"- {check}")
        if report.get("escalate_to"):
            st.text(f"Escalate to: {report['escalate_to']}")

    if report.get("alternative_hypotheses"):
        with st.expander("Alternative hypotheses"):
            rows = [
                {
                    "category": hypothesis["category"],
                    "origin": hypothesis.get("origin_service") or "",
                    "score": hypothesis["score"],
                    "statement": hypothesis["statement"],
                }
                for hypothesis in report["alternative_hypotheses"]
            ]
            st.dataframe(rows, hide_index=True)


def evidence(run: dict) -> None:
    with st.expander("Evidence"):
        response = api("GET", f"/runs/{run['run_id']}/evidence")
        log_lines = response.json() if response is not None and response.status_code == 200 else []
        if log_lines:
            st.caption("Log lines cited in the report (masked)")
            rows = [
                {
                    "log": f"log:{line['log_id']}",
                    "time": ist(line["ts"]),
                    "service": line["service"],
                    "code": line["error_code"] or "",
                    "message": line["message"],
                }
                for line in log_lines
            ]
            st.dataframe(rows, hide_index=True, width="stretch")

        for step in run["steps"]:
            knowledge = (step.get("output") or {}).get("knowledge")
            if not knowledge:
                continue
            st.caption(f"Knowledge-base matches (query: {knowledge['query_text'][:120]})")
            rows = [
                {
                    "ref": f"kb:{hit['chunk_id']}",
                    "title": hit["title"],
                    "cosine": hit["cosine"],
                    "code match": hit["code_match"],
                    "text": hit["content"],
                }
                for hit in knowledge["hits"]
            ]
            st.dataframe(rows, hide_index=True, width="stretch")


def review_form(run: dict) -> None:
    pending = run["status"] == "awaiting_review"
    st.subheader("Review" + (" (required)" if pending else ""))
    if pending and run.get("review_reasons"):
        st.text("Why: " + "; ".join(run["review_reasons"]))
    for past in run["reviews"]:
        line = f"{past['decision']} by {past['reviewer']} at {ist(past['reviewed_at'])}"
        if past["decision"] == "corrected":
            line += f" -> {past['corrected_category']} / {past['corrected_origin']}"
        st.text(line)

    report = run.get("report") or {}
    with st.form(f"review-{run['run_id']}"):
        decision = st.radio("Decision", ["approved", "corrected", "rejected"], horizontal=True)
        current_category = report.get("root_cause_category", "UNKNOWN")
        category = st.selectbox(
            "Correct category", CATEGORIES, index=CATEGORIES.index(current_category)
        )
        current_origin = report.get("origin_service") or "api-gateway"
        origin = st.selectbox("Correct origin", SERVICES, index=SERVICES.index(current_origin))
        comments = st.text_area("Comments", max_chars=2000)
        if st.form_submit_button("Submit review"):
            body = {"decision": decision, "comments": comments or None}
            if decision == "corrected":
                body |= {"corrected_category": category, "corrected_origin": origin}
            response = api("POST", f"/runs/{run['run_id']}/review", json=body)
            if response is not None and response.status_code == 200:
                st.session_state["run"] = response.json()
                st.rerun()
            else:
                st.error(error_message(response, "review failed"))


def follow(run_id: str) -> dict | None:
    """Poll a run, printing each agent step as it finishes; return the run once it stops."""
    with st.status("Analysing", expanded=True) as status:
        steps_shown = 0
        for _ in range(MAX_POLLS):
            response = api("GET", f"/runs/{run_id}")
            if response is None or response.status_code != 200:
                status.update(label="Lost contact with the API", state="error")
                return None
            run = response.json()
            for step in run["steps"][steps_shown:]:
                why = f" ({step['reason']})" if step["reason"] else ""
                st.write(f"{step['agent']}: {step['status']}, {step['duration_ms']} ms{why}")
            steps_shown = len(run["steps"])
            if run["status"] != "running":
                status.update(
                    label=RUN_STATUS_LABELS[run["status"]],
                    state="error" if run["status"] == "failed" else "complete",
                    expanded=False,
                )
                return run
            time.sleep(POLL_SECONDS)
    return None


def run_view(run: dict) -> None:
    st.divider()
    calls = f"{run['llm_calls']} LLM calls"
    if run.get("cache_hits"):
        calls += f" ({run['cache_hits']} from cache)"
    st.caption(
        f"Run {run['run_id']} · {run['status']} · "
        f"{(run['latency_ms'] or 0) / 1000:.1f} s · {calls} · "
        f"{run['tokens_in'] + run['tokens_out']} tokens"
    )
    warnings(run)
    if run.get("report"):
        report_card(run)
    elif run["status"] == "awaiting_review":
        st.info("The report is ready for review; it is stored once you decide.")
    with st.expander("Agent trace", expanded=False):
        trace_table(run)
    evidence(run)
    if run["status"] in ("awaiting_review", "completed"):
        review_form(run)


# --------------------------------------------------------------------------- page
def main() -> None:
    incident_id = sidebar()
    if not incident_id:
        return
    incidents = api("GET", "/incidents").json()
    incident = next(item for item in incidents if item["incident_id"] == incident_id)
    st.title(incident_id)
    affected = ", ".join(incident["affected_services"]) or "not stated"
    st.caption(
        f"{incident['severity']} · reported {ist(incident['reported_at'])} · affected: {affected}"
    )
    st.text(incident["title"])
    if st.button("Analyze", type="primary"):
        response = api("POST", "/analyze", json={"incident_id": incident_id})
        if response is None or response.status_code != 202:
            st.error(error_message(response, "could not start"))
        else:
            st.session_state["run"] = follow(response.json()["run_id"])

    run = st.session_state.get("run")
    if run and run.get("incident_id") == incident_id:
        run_view(run)


main()
