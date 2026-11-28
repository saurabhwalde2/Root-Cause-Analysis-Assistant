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

API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
IST = ZoneInfo("Asia/Kolkata")
CATEGORIES = [
    "DB_POOL_EXHAUSTION",
    "CACHE_TIMEOUT",
    "TLS_CERT_EXPIRED",
    "BAD_CONFIG_DEPLOY",
    "THIRD_PARTY_TIMEOUT",
    "MQ_CONSUMER_LAG",
    "DISK_FULL",
    "MEMORY_LEAK_OOM",
    "DNS_FAILURE",
    "UPSTREAM_RATE_LIMIT",
    "AUTH_KEY_MISMATCH",
    "DB_MIGRATION_LOCK",
    "UNKNOWN",
]
SERVICES = [
    "api-gateway",
    "auth-service",
    "order-service",
    "payment-service",
    "inventory-service",
    "notification-service",
    "redis-cache",
    "postgres-payments",
    "kafka-broker",
    "ext-payment-provider",
]
RISK = {"low": "low risk", "medium": "medium risk", "high": "high risk"}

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
    try:
        return httpx.request(method, f"{API}{path}", timeout=15, **kwargs)
    except httpx.HTTPError:
        return None


def ist(value: str | None) -> str:
    if not value:
        return ""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone(IST).strftime("%d %b %H:%M:%S IST")


# --------------------------------------------------------------------------- sidebar
def sidebar() -> str | None:
    st.sidebar.title("RCA Assistant")
    health = api("GET", "/health")
    if health is None:
        st.sidebar.error(f"API not reachable at {API}")
        st.stop()
    h = health.json()
    st.sidebar.caption(
        f"API {'ok' if h.get('db') else 'degraded'} · LLM "
        f"{'on' if h.get('llm') else 'off (deterministic reports)'}"
    )
    q = api("GET", "/quota")
    if q is not None and q.status_code == 200:
        quota = q.json()
        left = min(quota["left"].values()) if quota["left"] else 0
        st.sidebar.caption(f"LLM requests left today: {left} · resets {quota['resets_at_ist']}")
        if quota["llm_enabled"] and left == 0:
            st.sidebar.warning("LLM quota reached: showing evidence-only analysis")

    incidents = api("GET", "/incidents")
    rows = incidents.json() if incidents is not None and incidents.status_code == 200 else []
    if not rows:
        st.sidebar.info("No incidents loaded. Run the seed job first.")
        return None
    labels = {
        f"{r['incident_id']} · {r['severity']} · {r['title']}": r["incident_id"] for r in rows
    }
    choice = st.sidebar.selectbox("Incident", list(labels), index=0)
    with st.sidebar.expander("New incident"):
        custom_form()
    return labels[choice]


def custom_form() -> None:
    with st.form("custom", clear_on_submit=True):
        inc_id = st.text_input("Incident ID", placeholder="INC-5001")
        title = st.text_input("Title")
        symptom = st.text_area("What are users seeing?")
        severity = st.selectbox("Severity", ["SEV1", "SEV2", "SEV3", "SEV4"], index=1)
        reported = st.text_input(
            "Reported at (UTC, ISO)", value=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        affected = st.multiselect("Affected services", SERVICES)
        if st.form_submit_button("Create"):
            r = api(
                "POST",
                "/incidents",
                json={
                    "incident_id": inc_id,
                    "title": title,
                    "symptom": symptom,
                    "severity": severity,
                    "reported_at": reported,
                    "affected_services": affected,
                },
            )
            if r is not None and r.status_code == 201:
                st.success(f"{inc_id} created")
            else:
                st.error(r.json().get("error", "could not create") if r is not None else "API down")


# --------------------------------------------------------------------------- run views
def trace_table(run: dict) -> None:
    rows = [
        {
            "agent": s["agent"],
            "status": s["status"],
            "ms": s["duration_ms"],
            "LLM calls": s["llm_calls"],
            "tool calls": s["tool_calls"],
            "refused": s["refused_tools"],
            "why it ran": s["reason"] or "",
            "notes": s["error"] or "",
        }
        for s in run["steps"]
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)


def warnings(run: dict) -> None:
    chips = []
    for s in run["steps"]:
        out = s.get("output") or {}
        flags = (out.get("log_findings") or {}).get("injection_flags", 0)
        if flags:
            chips.append(f"{flags} log line(s) quarantined as possible prompt injection")
    if run.get("used_fallback"):
        chips.append("Fallback model used for at least one step")
    report = run.get("report") or {}
    if report.get("deterministic"):
        chips.append("Deterministic report: produced without the LLM")
    if run.get("error"):
        chips.append(f"Run error: {run['error']}")
    for c in chips:
        st.warning(c)


def report_card(run: dict) -> None:
    rep = run["report"]
    c1, c2, c3 = st.columns([1.3, 1.1, 1])
    c1.metric("Root cause", rep["root_cause_category"])
    c2.metric("Origin service", rep.get("origin_service") or "unknown")
    c3.metric("Confidence", f"{rep['confidence']:.2f}")
    st.progress(min(max(float(rep["confidence"]), 0.0), 1.0))
    st.subheader("Summary")
    st.text(rep["summary"])
    st.subheader("Reasoning")
    for i, step in enumerate(rep["reasoning_steps"], 1):
        st.text(f"{i}. {step}")
    if rep.get("evidence_refs"):
        st.caption("Cited evidence")
        st.code("  ".join(rep["evidence_refs"]), language=None)
    left, right = st.columns(2)
    with left:
        st.subheader("Recommended fix")
        for f in rep.get("recommended_fix", []):
            st.text(f"{f['order']}. [{RISK.get(f['risk'], f['risk'])}] {f['action']}")
        st.caption("Suggestions for an engineer. The assistant never runs them.")
    with right:
        st.subheader("Verify the fix")
        for v in rep.get("verification_steps", []):
            st.text(f"- {v}")
        if rep.get("escalate_to"):
            st.text(f"Escalate to: {rep['escalate_to']}")
    if rep.get("alternative_hypotheses"):
        with st.expander("Alternative hypotheses"):
            st.dataframe(
                [
                    {
                        "category": a["category"],
                        "origin": a.get("origin_service") or "",
                        "score": a["score"],
                        "statement": a["statement"],
                    }
                    for a in rep["alternative_hypotheses"]
                ],
                hide_index=True,
            )


def evidence(run: dict) -> None:
    with st.expander("Evidence"):
        lines = api("GET", f"/runs/{run['run_id']}/evidence")
        if lines is not None and lines.status_code == 200 and lines.json():
            st.caption("Log lines cited in the report (masked)")
            st.dataframe(
                [
                    {
                        "log": f"log:{x['log_id']}",
                        "time": ist(x["ts"]),
                        "service": x["service"],
                        "code": x["error_code"] or "",
                        "message": x["message"],
                    }
                    for x in lines.json()
                ],
                hide_index=True,
                use_container_width=True,
            )
        for s in run["steps"]:
            k = (s.get("output") or {}).get("knowledge")
            if k:
                st.caption(f"Knowledge-base matches (query: {k['query_text'][:120]})")
                st.dataframe(
                    [
                        {
                            "ref": f"kb:{h['chunk_id']}",
                            "title": h["title"],
                            "cosine": h["cosine"],
                            "code match": h["code_match"],
                            "text": h["content"],
                        }
                        for h in k["hits"]
                    ],
                    hide_index=True,
                    use_container_width=True,
                )


def review_form(run: dict) -> None:
    pending = run["status"] == "awaiting_review"
    st.subheader("Review" + (" (required)" if pending else ""))
    if run["reviews"]:
        for r in run["reviews"]:
            st.text(
                f"{r['decision']} by {r['reviewer']} at {ist(r['reviewed_at'])}"
                + (
                    f" -> {r['corrected_category']} / {r['corrected_origin']}"
                    if r["decision"] == "corrected"
                    else ""
                )
            )
    rep = run.get("report") or {}
    with st.form(f"review-{run['run_id']}"):
        decision = st.radio("Decision", ["approved", "corrected", "rejected"], horizontal=True)
        default_cat = rep.get("root_cause_category", "UNKNOWN")
        cat = st.selectbox("Correct category", CATEGORIES, index=CATEGORIES.index(default_cat))
        origin = st.selectbox(
            "Correct origin",
            SERVICES,
            index=SERVICES.index(rep.get("origin_service") or "api-gateway"),
        )
        comments = st.text_area("Comments", max_chars=2000)
        if st.form_submit_button("Submit review"):
            body = {"decision": decision, "comments": comments or None}
            if decision == "corrected":
                body |= {"corrected_category": cat, "corrected_origin": origin}
            r = api("POST", f"/runs/{run['run_id']}/review", json=body)
            if r is not None and r.status_code == 200:
                st.session_state["run"] = r.json()
                st.rerun()
            else:
                st.error(r.json().get("error", "review failed") if r is not None else "API down")


def follow(run_id: str) -> dict | None:
    with st.status("Analysing", expanded=True) as status:
        seen = 0
        for _ in range(400):
            r = api("GET", f"/runs/{run_id}")
            if r is None or r.status_code != 200:
                status.update(label="Lost contact with the API", state="error")
                return None
            run = r.json()
            for s in run["steps"][seen:]:
                why = f" ({s['reason']})" if s["reason"] else ""
                st.write(f"{s['agent']}: {s['status']}, {s['duration_ms']} ms{why}")
            seen = len(run["steps"])
            if run["status"] != "running":
                label = {
                    "completed": "Done",
                    "awaiting_review": "Done: waiting for your review",
                    "failed": "Failed",
                }[run["status"]]
                status.update(
                    label=label,
                    state="error" if run["status"] == "failed" else "complete",
                    expanded=False,
                )
                return run
            time.sleep(0.8)
    return None


# --------------------------------------------------------------------------- page
incident_id = sidebar()
if incident_id:
    inc = next(
        (i for i in api("GET", "/incidents").json() if i["incident_id"] == incident_id), None
    )
    st.title(f"{incident_id}")
    st.caption(
        f"{inc['severity']} · reported {ist(inc['reported_at'])} · affected: "
        f"{', '.join(inc['affected_services']) or 'not stated'}"
    )
    st.text(inc["title"])
    if st.button("Analyze", type="primary"):
        r = api("POST", "/analyze", json={"incident_id": incident_id})
        if r is None or r.status_code != 202:
            st.error(r.json().get("error", "could not start") if r is not None else "API down")
        else:
            st.session_state["run"] = follow(r.json()["run_id"])

    run = st.session_state.get("run")
    if run and run.get("incident_id") == incident_id:
        st.divider()
        st.caption(
            f"Run {run['run_id']} · {run['status']} · "
            f"{(run['latency_ms'] or 0) / 1000:.1f} s · {run['llm_calls']} LLM calls · "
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
