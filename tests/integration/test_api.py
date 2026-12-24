"""API behaviour against the real database (deterministic mode: no LLM calls). TC-20, TC-22."""

import time

import pytest
from fastapi.testclient import TestClient
from tests.accounts import account

from rca.api.main import create_app
from rca.db.pool import connect
from rca.orchestration.graph import make_checkpointer
from rca.services.deps import build_deps
from rca.services.rca_service import RCAService

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def client(settings, db_available):
    """A TestClient over the real database, with the LLM switched off."""
    if not db_available:
        pytest.skip("database not reachable")

    def factory():
        """Build the service and a function that closes it and its pools."""
        deps = build_deps(settings, use_llm=False)
        pool, saver = make_checkpointer(settings)
        svc = RCAService(deps, saver, default_run_mode="test")
        return svc, lambda: (svc.shutdown(), pool.close(), deps.close())

    app = create_app(factory)
    with TestClient(app, base_url="http://localhost") as c, account(settings, "lead") as (_, token):
        c.headers["Authorization"] = f"Bearer {token}"
        if not c.get("/incidents").json():
            pytest.skip("no dataset loaded")
        yield c


def wait_for(client: TestClient, run_id: str, timeout: float = 60) -> dict:
    """Poll a run until it leaves `running`; fail after `timeout` seconds."""
    end = time.time() + timeout
    while time.time() < end:
        run = client.get(f"/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.5)
    raise AssertionError("run did not finish")


def test_health(client) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["db"] is True


def test_the_incident_list_carries_the_ticket_text(client) -> None:
    assert all(item["symptom"] for item in client.get("/incidents").json())


def test_analyze_returns_202_and_the_run_ends_awaiting_review(client) -> None:
    incident = client.get("/incidents").json()[0]["incident_id"]
    r = client.post("/analyze", json={"incident_id": incident})
    assert r.status_code == 202
    run = wait_for(client, r.json()["run_id"])
    # deterministic reports are capped at 0.4 confidence, so every one asks for review
    assert run["status"] == "awaiting_review"
    assert run["latency_ms"] > 0  # totals are recorded when the run pauses, not only at the end
    assert any(reason.startswith("confidence") for reason in run["review_reasons"])
    agents = [s["agent"] for s in run["steps"]]
    assert agents[:3] == ["intake_guard", "log_analysis", "error_correlation"]
    assert "solution" in agents and "verifier" in agents


def test_review_flow_approve_then_correct(client) -> None:  # TC-22
    incident = client.get("/incidents").json()[1]["incident_id"]
    run_id = client.post("/analyze", json={"incident_id": incident}).json()["run_id"]
    paused = wait_for(client, run_id)
    assert paused["status"] == "awaiting_review"
    approved = client.post(f"/runs/{run_id}/review", json={"decision": "approved"}).json()
    assert approved["status"] == "completed" and len(approved["reviews"]) == 1
    assert approved["latency_ms"] == paused["latency_ms"]  # the reviewer's time is not counted
    assert approved["review_reasons"] == []
    assert approved["report"] is not None
    corrected = client.post(
        f"/runs/{run_id}/review",
        json={
            "decision": "corrected",
            "corrected_category": "DNS_FAILURE",
            "corrected_origin": "auth-service",
            "comments": "it's DNS; it's always DNS",
        },
    ).json()
    assert corrected["status"] == "completed" and len(corrected["reviews"]) == 2
    assert corrected["reviews"][1]["corrected_category"] == "DNS_FAILURE"


@pytest.mark.parametrize(
    "body",
    [
        {"incident_id": "INC-1'; DROP TABLE x;--"},  # TC-20
        {"incident_id": "INC-2041", "extra": 1},
        {},
    ],
)
def test_bad_analyze_requests_are_422(client, body) -> None:
    r = client.post("/analyze", json=body)
    assert r.status_code == 422 and "error" in r.json()


def test_oversized_body_is_rejected(client) -> None:
    r = client.post(
        "/analyze",
        content=b'{"incident_id": "' + b"x" * 70_000 + b'"}',
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 413


def test_unknown_or_malformed_run_is_404(client) -> None:
    assert client.get("/runs/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get("/runs/not-a-uuid").status_code == 404
    assert client.post("/analyze", json={"incident_id": "INC-999998"}).status_code == 404


def test_free_text_with_quotes_round_trips(client, settings) -> None:
    text = "can't connect; DB says 'too many clients' -- \"retry\" didn't help"
    body = {
        "incident_id": f"INC-{int(time.time()) % 900000 + 100000}",
        "title": "DB errors",
        "symptom": text,
        "severity": "SEV3",
        "reported_at": "2026-11-02T10:48:00Z",
    }
    r = client.post("/incidents", json=body)
    try:
        assert r.status_code == 201 and r.json()["symptom"] == text
        assert client.post("/incidents", json=body).status_code == 409
    finally:
        # The database is shared with the demo, where a leftover would count on the dashboard.
        # Only this test's own incident is deleted: on a 409 the ID belonged to someone else.
        if r.status_code == 201:
            with connect(settings, "owner", autocommit=True) as conn:
                conn.execute(
                    "DELETE FROM app.incidents WHERE incident_id = %s", (body["incident_id"],)
                )


def test_quota_endpoint(client) -> None:
    q = client.get("/quota").json()
    assert q["llm_enabled"] is False and "IST" in q["resets_at_ist"]


def test_a_run_cut_off_by_a_restart_is_closed_when_it_is_read(client, settings) -> None:
    incident_id = client.get("/incidents").json()[0]["incident_id"]
    recent = client.app.state.service.deps.repo.start_run(incident_id, "test")
    stuck = client.app.state.service.deps.repo.start_run(incident_id, "test")
    too_old = settings.run_deadline_s + settings.run_orphan_grace_s + 30
    with connect(settings, "owner", autocommit=True) as conn:  # as if its process died
        conn.execute(
            "UPDATE app.analysis_runs SET started_at = now() - make_interval(secs => %s) "
            "WHERE run_id = %s",
            (too_old, stuck),
        )
    swept = client.get(f"/runs/{stuck}").json()
    assert swept["status"] == "failed" and swept["error"] == "interrupted by restart"
    assert client.get(f"/runs/{recent}").json()["status"] == "running"  # may still be alive
    client.app.state.service.deps.repo.finish_run(
        recent, "failed", settings.llm_model_fallback, False, "test cleanup"
    )


def test_reading_an_old_run_this_process_still_holds_leaves_it_running(client, settings) -> None:
    service = client.app.state.service
    incident_id = client.get("/incidents").json()[0]["incident_id"]
    queued = service.deps.repo.start_run(incident_id, "test")
    too_old = settings.run_deadline_s + settings.run_orphan_grace_s + 30
    with connect(settings, "owner", autocommit=True) as conn:  # waited long for a worker
        conn.execute(
            "UPDATE app.analysis_runs SET started_at = now() - make_interval(secs => %s) "
            "WHERE run_id = %s",
            (too_old, queued),
        )
    service._live.add(queued)  # as start_run does before handing the run to a worker
    try:
        assert client.get(f"/runs/{queued}").json()["status"] == "running"
    finally:
        service._live.discard(queued)
        service.deps.repo.finish_run(
            queued, "failed", settings.llm_model_fallback, False, "test cleanup"
        )


def test_the_latest_run_is_the_one_the_dashboard_shows(client) -> None:
    rows = client.get("/dashboard").json()["incidents"]
    analysed = [row for row in rows if row["run_id"]][:3]
    never = [row for row in rows if not row["run_id"]][:1]
    assert analysed and never
    for row in analysed + never:
        run = client.get(f"/incidents/{row['incident_id']}/latest-run").json()["run"]
        assert (run and run["run_id"]) == row["run_id"]


def test_dashboard_counts_every_incident_once(client) -> None:
    body = client.get("/dashboard").json()
    incidents = client.get("/incidents").json()
    assert body["run_mode"] == "test"  # this client's runs; demo runs are not counted here
    assert body["total"] == len(incidents) == len(body["incidents"])
    assert sum(body["counts"].values()) == body["total"]
    assert sum(body["resolutions"].values()) == body["total"]
    assert sum(sum(counts.values()) for counts in body["by_level"].values()) == body["total"]
    hourly = client.get("/dashboard", params={"bucket": "hour"}).json()
    assert sum(point["reported"] for point in hourly["trend"]) <= body["total"]
