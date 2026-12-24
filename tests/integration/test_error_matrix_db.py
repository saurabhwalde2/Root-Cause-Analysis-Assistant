"""Error-matrix rows that need the real database (DESIGN §6)."""

import pytest

from rca.agents import log_analysis
from rca.db.pool import connect
from rca.db.repositories import LLMCallRecord
from rca.orchestration.sequential import run_sequential
from rca.services.deps import build_deps
from rca.services.rca_service import RCAService

pytestmark = pytest.mark.integration


@pytest.fixture
def deps(settings, require_db):
    """Real dependencies without the LLM; skips if no dataset is loaded."""
    with build_deps(settings, use_llm=False) as deps:
        if not deps.repo.list_incidents():
            pytest.skip("no dataset loaded")
        yield deps


def test_runs_left_running_by_a_crash_are_failed_at_the_next_start(deps, settings) -> None:
    incident_id = deps.repo.list_incidents()[0]["incident_id"]
    # Not "test" runs: another test session on this database may be in the middle of one.
    old, fresh = (deps.repo.start_run(incident_id, "demo") for _ in range(2))
    old_eval, live_eval = (deps.repo.start_run(incident_id, "eval") for _ in range(2))
    with connect(settings, "owner", autocommit=True) as conn:
        conn.execute(
            "UPDATE app.analysis_runs SET started_at = now() - interval '10 minutes' "
            "WHERE run_id = ANY(%s::uuid[])",
            ([old, old_eval],),
        )
    service = RCAService(deps, None)  # the API's own run mode
    try:
        assert service.recover_runs() >= 3
        for run_id in (old, fresh, old_eval):
            swept = deps.repo.get_run(run_id)
            assert swept["status"] == "failed" and swept["error"] == "interrupted by restart"
        # An evaluation is another process and may still be working on this one.
        assert deps.repo.get_run(live_eval)["status"] == "running"
    finally:
        for run_id in (fresh, live_eval):
            deps.repo.finish_run(run_id, "failed", settings.llm_model_fallback, False, "clean-up")


def test_a_failed_run_is_not_reopened_by_a_late_finish(deps, settings) -> None:
    incident_id = deps.repo.list_incidents()[0]["incident_id"]
    run_id = deps.repo.start_run(incident_id, "test")
    deps.repo.finish_run(run_id, "failed", settings.llm_model_fallback, False, "closed as orphan")
    deps.repo.finish_run(run_id, "completed", settings.llm_model_fallback, True)  # the late finish
    run = deps.repo.get_run(run_id)
    assert run["status"] == "failed" and run["error"] == "closed as orphan"


def test_only_the_run_being_read_is_closed_as_an_orphan(deps, settings) -> None:
    incident_id = deps.repo.list_incidents()[0]["incident_id"]
    read, other = (deps.repo.start_run(incident_id, "test") for _ in range(2))
    with connect(settings, "owner", autocommit=True) as conn:
        conn.execute(
            "UPDATE app.analysis_runs SET started_at = now() - interval '10 minutes' "
            "WHERE run_id = ANY(%s::uuid[])",
            ([read, other],),
        )
    assert deps.repo.fail_orphan(read, settings.run_deadline_s) is True
    assert deps.repo.get_run(other)["status"] == "running"
    assert deps.repo.fail_orphan(read, settings.run_deadline_s) is False  # already closed
    deps.repo.finish_run(other, "failed", settings.llm_model_fallback, False, "test cleanup")


def test_a_sequential_run_is_closed_when_it_finishes(deps) -> None:
    row = deps.repo.get_incident(deps.repo.list_incidents()[0]["incident_id"])
    result = run_sequential(deps, row, run_mode="test")
    run = deps.repo.get_run(result.run_id)
    assert run["status"] == "completed" and run["finished_at"] is not None
    assert run["deterministic"] is True  # no LLM in this test


def test_a_sequential_run_that_raises_is_failed_with_the_reason(deps, monkeypatch) -> None:
    def broken(incident, ctx):
        """Stand-in for log analysis that fails outright."""
        raise RuntimeError("log store unreachable")

    monkeypatch.setattr(log_analysis, "run", broken)
    row = deps.repo.get_incident(deps.repo.list_incidents()[0]["incident_id"])
    with pytest.raises(RuntimeError):
        run_sequential(deps, row, run_mode="test")
    newest = deps.repo._dicts(
        "SELECT run_id::text AS run_id, status, error FROM app.analysis_runs "
        "WHERE run_mode = 'test' ORDER BY started_at DESC LIMIT 1"
    )[0]
    assert newest["status"] == "failed" and "log store unreachable" in newest["error"]
    step = deps.repo.get_run(newest["run_id"])["steps"][0]
    assert step["agent"] == "log_analysis" and step["status"] == "error"


def test_run_totals_count_a_failed_call_the_way_the_budget_does(deps, settings) -> None:
    incident_id = deps.repo.list_incidents()[0]["incident_id"]
    run_id = deps.repo.start_run(incident_id, "test")
    step_id = deps.repo.start_step(run_id, "solution")
    for attempt, error in ((1, "ServerError 503"), (2, "ServerError 503")):  # one logical call
        deps.repo.record_llm_call(
            LLMCallRecord(
                run_id=run_id,
                agent_name="solution",
                task="solution",
                model="primary-model",
                attempt=attempt,
                cached=False,
                valid_first_try=None,
                repaired=False,
                tokens_in=0,
                tokens_out=0,
                tokens_thinking=0,
                latency_ms=900,
                wait_ms=0,
                error=error,
            )
        )
    deps.repo.finish_step(step_id, "fallback", None, 1, 0, 0, 1800, "retries used up")
    deps.repo.finish_run(run_id, "completed", settings.llm_model_fallback, True)
    assert deps.repo.get_run(run_id)["llm_calls"] == 1  # was 0: only successful requests counted


@pytest.mark.parametrize("model", ["m-fallback", "m-backup"])
def test_a_run_answered_by_another_model_is_marked(deps, model) -> None:
    incident_id = deps.repo.list_incidents()[0]["incident_id"]
    run_id = deps.repo.start_run(incident_id, "test")
    deps.repo.record_llm_call(LLMCallRecord("solution", model, run_id, "solution"))
    deps.repo.finish_run(run_id, "completed", "m-fallback", False, backup_model="m-backup")
    assert deps.repo.get_run(run_id)["used_fallback"] is True
