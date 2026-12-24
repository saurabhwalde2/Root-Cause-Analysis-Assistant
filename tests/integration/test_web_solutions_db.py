"""Solutions from the web through the whole graph and the API, with a fake search and model."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from psycopg import errors
from tests.accounts import account
from tests.fakes import FakeLLMGateway
from tests.integration.test_graph_e2e import draft, refs_from
from tests.unit.test_web_solution import PAGES, FakeWeb, step

from rca.api.main import create_app
from rca.orchestration.graph import make_checkpointer
from rca.schemas.llm import (
    GroundingLLM,
    LogObservationsLLM,
    QueryRewriteLLM,
    ToolRequest,
    WebSolutionLLM,
)
from rca.schemas.state import HumanReview
from rca.services.deps import build_deps
from rca.services.rca_service import RCAService

pytestmark = pytest.mark.integration
# No dataset reaches back this far, so an analysis here finds no logs.
TICKET = {
    "title": "system failed error",
    "symptom": "Something went wrong. Please try again. Seen by ops@example.com",
    "severity": "SEV2",
    "reported_at": "2003-04-04T10:48:00Z",
}


@pytest.fixture(scope="module")
def service(settings, db_available) -> Iterator[RCAService]:
    """The service over the test database, with a fake model and a fake web search."""
    if not db_available:
        pytest.skip("database not reachable")
    deps = build_deps(settings, use_llm=False)
    answer = WebSolutionLLM(useful=True, cause="No free port.", steps=[step(1), step(5)])
    deps.gateway = FakeLLMGateway(
        {
            "expand_search.rewrite": QueryRewriteLLM(query="payment errors"),
            "web_solution.suggest": answer,
        }
    )
    pool, saver = make_checkpointer(settings)
    service = RCAService(deps, saver, default_run_mode="demo")
    yield service
    service.shutdown()
    pool.close()
    deps.close()


@pytest.fixture
def client(service) -> Iterator[TestClient]:
    """The API over that service, with nobody signed in."""
    app = create_app(lambda: (service, lambda: None))
    with TestClient(app, base_url="http://localhost") as c:
        yield c


def by(token: str) -> dict:
    """The header that signs a request in."""
    return {"headers": {"Authorization": f"Bearer {token}"}}


def test_suggested_stored_decided_and_reviewed(client, service, settings) -> None:
    web = service.deps.web = FakeWeb(PAGES)
    with account(settings) as (name, token), account(settings) as (_, other):
        body = TICKET | {"incident_id": "INC-94001"}
        assert client.post("/incidents", json=body, **by(token)).status_code == 201
        run_id = service.start_run("INC-94001", wait=True)
        run = client.get(f"/runs/{run_id}", **by(token)).json()

        assert run["status"] == "awaiting_review"
        assert web.queries == [
            "system failed error. Something went wrong. Please try again. Seen by"
        ]
        found = run["web_suggestion"]
        assert found["outcome"] == "suggested" and [s["source"] for s in found["steps"]] == [1]
        assert found["sources"][0]["url"] == "https://example.org/a" and found["decision"] is None
        assert run["report"]["root_cause_category"] == "UNKNOWN"
        assert run["report"]["confidence"] == 0.2  # as without the web
        assert [s["agent"] for s in run["steps"]][-1] == "web_search"

        path = f"/runs/{run_id}/web-suggestion/decision"
        assert client.post(path, json={"decision": "accepted"}, **by(other)).status_code == 404
        assert client.post(path, json={"decision": "maybe"}, **by(token)).status_code == 422
        assert client.post(path, json={"decision": "accepted"}).status_code == 401
        kept = client.post(path, json={"decision": "accepted"}, **by(token)).json()
        assert kept["web_suggestion"]["decision"] == "accepted"
        assert kept["web_suggestion"]["decided_by"] == name and kept["status"] == "awaiting_review"
        save = f"/runs/{run_id}/web-suggestion/kb-draft"
        assert client.post(save, **by(token)).status_code == 409  # not fixed yet
        fixed = {"status": "resolved", "version": 0, "comment": "added ports, pages load"}
        client.post("/incidents/INC-94001/status", json=fixed, **by(token))
        assert client.post(save, **by(other)).status_code == 404
        saved = client.post(save, **by(token)).json()
        assert (saved["status"], saved["created_by"]) == ("draft", name)
        assert saved["source_urls"] == ["https://example.org/a"]
        assert saved["verification"] == "added ports, pages load"
        why = {"decision": "rejected", "reason": "asked ops@example.com, not it"}
        changed = client.post(path, json=why, **by(token)).json()["web_suggestion"]
        assert changed["decision"] == "rejected" and "ops@example.com" not in changed["reason"]

        done = service.review(run_id, HumanReview(decision="approved", reviewer=name))
        assert done["status"] == "completed" and done["web_suggestion"]["decision"] == "rejected"


@pytest.mark.parametrize("web", [None, FakeWeb([]), FakeWeb(ValueError("bug"))])
def test_the_report_waits_for_review_whatever_the_search_does(
    client, service, settings, web
) -> None:
    service.deps.web = web
    with account(settings) as (_, token):
        ticket = TICKET | {"incident_id": "INC-94002"}
        assert client.post("/incidents", json=ticket, **by(token)).status_code == 201
        run = service.get_run(service.start_run("INC-94002", wait=True))
        assert run["status"] == "awaiting_review" and run["report"]["confidence"] == 0.2
        found = run["web_suggestion"]
        assert found is None or found["outcome"] == "nothing_useful"
        path = f"/runs/{run['run_id']}/web-suggestion/decision"
        reply = client.post(path, json={"decision": "accepted"}, **by(token))
        assert reply.status_code == 409


def test_the_search_has_its_own_call_after_the_run_used_all_of_its(
    client, service, settings, connect_as, monkeypatch
) -> None:
    reported_at = (
        connect_as("eval")
        .execute(
            "SELECT i.reported_at FROM app.incidents i JOIN eval.ground_truth g "
            "USING (incident_id) WHERE g.root_cause_category = 'UNKNOWN' "
            "ORDER BY incident_id LIMIT 1"
        )
        .fetchone()[0]
    )
    monkeypatch.setattr(service.deps.settings, "llm_max_calls_per_run", 4)
    web = service.deps.web = FakeWeb(PAGES)
    before = service.deps.gateway.responses
    service.deps.gateway.responses = {
        **before,
        "log_analysis.tool_round": [ToolRequest(name="query_logs", args={})],
        "log_analysis.summary": LogObservationsLLM(
            observations=["errors"], suspected_services=[], requested_specialists=[]
        ),
        "solution.report": lambda call: draft("UNKNOWN", "", refs_from(call)[:1]),
        "verifier.grounding": GroundingLLM(unsupported_claims=[], verdict="supported"),
    }
    try:
        with account(settings) as (_, token):
            body = TICKET | {"incident_id": "INC-94003", "reported_at": reported_at.isoformat()}
            assert client.post("/incidents", json=body, **by(token)).status_code == 201
            run = service.get_run(service.start_run("INC-94003", wait=True))
    finally:
        service.deps.gateway.responses = before
    calls = {step["agent"]: step["llm_calls"] for step in run["steps"]}
    assert run["status"] == "awaiting_review" and calls.pop("web_search") == 1
    assert sum(calls.values()) == 4
    assert run["llm_calls"] == 5 and run["web_suggestion"]["outcome"] == "suggested"
    assert len(web.queries) == 1 and "system failed" not in web.queries[0]  # the error, not ticket


def test_the_app_can_change_only_the_decision(connect_as) -> None:
    for sql in (
        "UPDATE app.web_suggestions SET cause = 'x'",
        "DELETE FROM app.web_suggestions",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            connect_as("app").execute(sql)
    for role in ("agent_ro", "eval"):
        with pytest.raises(errors.InsufficientPrivilege):
            connect_as(role).execute("SELECT query FROM app.web_suggestions")
