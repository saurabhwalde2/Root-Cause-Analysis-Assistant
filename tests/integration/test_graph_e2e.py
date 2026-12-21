"""The whole graph on real data with a scripted LLM (TC-01, TC-16, TC-23)."""

import re

import pytest
from psycopg_pool import PoolTimeout
from tests.fakes import FakeLLMGateway

from rca.orchestration.graph import make_checkpointer
from rca.schemas.llm import (
    FixStepLLM,
    GroundingLLM,
    LogObservationsLLM,
    QueryRewriteLLM,
    RootCauseDraftLLM,
)
from rca.schemas.state import HumanReview
from rca.services.deps import build_deps
from rca.services.rca_service import RCAService

pytestmark = pytest.mark.integration


def refs_from(call: dict) -> list[str]:
    """The citable references listed in a solution prompt."""
    text = "\n".join(call["user_parts"])
    line = next(p for p in call["user_parts"] if p.startswith("Citable references:"))
    assert text  # the prompt was built
    return [r.strip() for r in line.removeprefix("Citable references:").split(",")]


def draft(category: str, origin: str, cite: list[str]) -> RootCauseDraftLLM:
    """A model draft naming `category` and `origin` that cites `cite`."""
    return RootCauseDraftLLM(
        root_cause_category=category,
        origin_service=origin,
        summary="summary",
        reasoning_steps=[f"origin fails first [{cite[0]}]", "matches the known issue"],
        confidence=0.9,
        evidence_refs=cite,
        alternative_hypotheses=[],
        recommended_fix=[
            FixStepLLM(
                action="restore the setting", risk="low", where="", how="", check="", source_ref=""
            )
        ],
        verification_steps=["error rate returns to zero"],
        escalate_to="",
    )


@pytest.fixture(scope="module")
def truth(connect_as_module):
    """Dev (shop) or IT labels by incident ID, non-ambiguous first; skips if nothing is loaded."""
    ev = connect_as_module("eval")
    rows = ev.execute(
        "SELECT incident_id, scenario_type, root_cause_category, origin_service "
        "FROM eval.ground_truth WHERE split IN ('dev', 'it') "
        "ORDER BY difficulty = 'ambiguous', incident_id"
    ).fetchall()
    if not rows:
        pytest.skip("no dataset loaded")
    return {r[0]: r for r in rows}


@pytest.fixture(scope="module")
def connect_as_module(settings, db_available):
    """Open connections as any role for the whole module."""
    import psycopg

    if not db_available:
        pytest.skip("database not reachable")
    opened = []

    def _open(role):
        """A connection as `role`, closed at the end of the module."""
        c = psycopg.connect(settings.dsn(role), autocommit=True)
        opened.append(c)
        return c

    yield _open
    for c in opened:
        c.close()


class _Closer:
    """Closes the service, its checkpointer pool and its dependency pools together."""

    def __init__(self, svc: RCAService, checkpoint_pool) -> None:
        """Keep the service and its checkpointer pool."""
        self.svc, self.checkpoint_pool = svc, checkpoint_pool

    def close(self) -> None:
        """Stop the service and close every pool it uses."""
        self.svc.shutdown()
        self.checkpoint_pool.close()
        self.svc.deps.close()


def service(settings, gateway) -> tuple[RCAService, _Closer]:
    """A real service over the database with a fake gateway."""
    deps = build_deps(settings, use_llm=False)
    deps.gateway = gateway
    checkpoint_pool, saver = make_checkpointer(settings)
    svc = RCAService(deps, saver, default_run_mode="test")
    return svc, _Closer(svc, checkpoint_pool)


def pick(truth: dict, *scenarios: str) -> tuple[str, str, str]:
    """(incident ID, category, origin) of the first incident of any of `scenarios`.

    Each test names the shop scenario and its internal IT counterpart, so it runs on either
    seeded dataset.
    """
    inc = next(r for r in truth.values() if r[1] in scenarios)
    return inc[0], inc[2], inc[3]


def common() -> dict:
    """Scripted answers for every task except the solution."""
    return {
        "log_analysis.tool_round": [],
        "log_analysis.summary": LogObservationsLLM(
            observations=["errors start at one service"],
            suspected_services=[],
            requested_specialists=[],
        ),
        "expand_search.rewrite": QueryRewriteLLM(query="timeout errors"),
        "verifier.grounding": GroundingLLM(unsupported_claims=[], verdict="supported"),
    }


def test_cascade_incident_end_to_end(settings, truth) -> None:  # TC-01 shape
    incident, category, origin = pick(truth, "payment_provider_timeouts", "isp_uplink_slow")

    def solve(call):
        kb = [r for r in refs_from(call) if r.startswith("kb:")]
        logs = [r for r in refs_from(call) if r.startswith("log:")]
        return draft(category, origin, [*logs[:1], *kb[:1]])

    gw = FakeLLMGateway({**common(), "solution.report": solve})
    svc, pool = service(settings, gw)
    try:
        run = svc.get_run(svc.start_run(incident, wait=True))
    finally:
        pool.close()
    rep = run["report"]
    assert run["status"] == "completed", run["error"]
    assert rep["root_cause_category"] == category and rep["origin_service"] == origin
    assert any(s["agent"] == "cascade_analyzer" for s in run["steps"])
    assert all(re.match(r"^(kb|log|chg):", r) for r in rep["evidence_refs"])
    assert sum(s["llm_calls"] for s in run["steps"]) <= 5
    assert not run["needs_review"]


def test_hallucinated_citation_is_regenerated_then_sent_to_review(settings, truth) -> None:
    incident, category, origin = pick(
        truth, "db_pool_after_config_reset", "ldap_pool_reset"
    )  # TC-16
    gw = FakeLLMGateway({**common(), "solution.report": draft(category, origin, ["kb:KI-999#c1"])})
    svc, pool = service(settings, gw)
    try:
        run_id = svc.start_run(incident, wait=True)
        run = svc.get_run(run_id)
        assert run["status"] == "awaiting_review"
        solutions = [s for s in run["steps"] if s["agent"] == "solution"]
        assert len(solutions) == 2 and "regeneration" in (solutions[1]["reason"] or "")
        run = svc.review(run_id, HumanReview(decision="rejected", comments="made-up reference"))
    finally:
        pool.close()
    rep = run["report"]
    assert "kb:KI-999#c1" not in rep["evidence_refs"]
    assert rep["confidence"] <= 0.4 and run["needs_review"]
    assert run["reviews"][0]["decision"] == "rejected"


def test_a_model_that_is_always_flagged_still_terminates(settings, truth) -> None:  # TC-23
    incident, category, origin = pick(truth, "inventory_thread_deadlock", "file_server_worker_hang")
    gw = FakeLLMGateway(
        {
            **common(),
            "verifier.grounding": GroundingLLM(
                unsupported_claims=["summary"], verdict="unsupported"
            ),
            "solution.report": lambda call: draft("CACHE_TIMEOUT", origin, refs_from(call)[:1]),
        }
    )
    svc, pool = service(settings, gw)
    try:
        run_id = svc.start_run(incident, wait=True)
        run = svc.get_run(run_id)
        agents = [s["agent"] for s in run["steps"]]
        assert run["status"] == "awaiting_review"
        assert agents.count("solution") <= 2 and agents.count("knowledge_search") <= 2
        assert sum(s["llm_calls"] for s in run["steps"]) <= 5
        run = svc.review(run_id, HumanReview(decision="approved"))
    finally:
        pool.close()
    # No retrieved KB document supports CACHE_TIMEOUT here, so the verifier demoted it.
    assert run["report"]["root_cause_category"] == "UNKNOWN"
    assert run["report"]["origin_service"] == origin
    assert run["report"]["alternative_hypotheses"][0]["category"] == "CACHE_TIMEOUT"


@pytest.mark.parametrize("second", ["approved", "rejected"])
def test_a_review_survives_a_failure_to_close_the_run(
    settings, truth, monkeypatch, second: str
) -> None:
    svc, pool = service(settings, None)  # no model: the report always asks for review
    try:
        run_id = svc.start_run(next(iter(truth)), wait=True)
        assert svc.get_run(run_id)["status"] == "awaiting_review"

        def fail(*args, **kwargs) -> None:
            """The database is gone when the run is closed."""
            raise PoolTimeout("no connection")

        with monkeypatch.context() as patch:
            patch.setattr(svc.deps.repo, "finish_run", fail)
            with pytest.raises(PoolTimeout):
                svc.review(run_id, HumanReview(decision="approved"))
        stuck = svc.get_run(run_id)
        assert stuck["status"] == "awaiting_review" and len(stuck["reviews"]) == 1

        run = svc.review(run_id, HumanReview(decision=second))
    finally:
        pool.close()
    assert run["status"] == "completed"
    assert [r["decision"] for r in run["reviews"]] == list(dict.fromkeys(["approved", second]))
