"""Error-matrix rows that need the real database (DESIGN §6)."""

import pytest

from rca.db.pool import connect
from rca.services.deps import build_deps

pytestmark = pytest.mark.integration


@pytest.fixture
def deps(settings, require_db):
    with build_deps(settings, use_llm=False) as deps:
        if not deps.repo.list_incidents():
            pytest.skip("no dataset loaded")
        yield deps


def test_a_run_left_running_by_a_restart_is_marked_failed(deps, settings) -> None:
    incident_id = deps.repo.list_incidents()[0]["incident_id"]
    stale = deps.repo.start_run(incident_id, "test")
    fresh = deps.repo.start_run(incident_id, "test")
    with connect(settings, "owner", autocommit=True) as conn:  # as if started 10 minutes ago
        conn.execute(
            "UPDATE app.analysis_runs SET started_at = now() - interval '10 minutes' "
            "WHERE run_id = %s",
            (stale,),
        )

    assert deps.repo.sweep_orphans(settings.run_deadline_s) >= 1
    swept = deps.repo.get_run(stale)
    assert swept["status"] == "failed" and swept["error"] == "interrupted by restart"
    assert deps.repo.get_run(fresh)["status"] == "running"  # still inside its deadline
    deps.repo.set_status(fresh, "failed", "test cleanup")
