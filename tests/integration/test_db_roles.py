"""Grant matrix for the four roles (ARCHITECTURE §7, SECURITY checklist, TC-21)."""

import psycopg
import pytest
from psycopg import errors

pytestmark = pytest.mark.integration


def _fails(conn: psycopg.Connection, sql: str, exc: type[Exception]) -> None:
    """Assert that running `sql` as `conn`'s role raises `exc`."""
    with pytest.raises(exc):
        conn.execute(sql)


def test_app_cannot_read_eval(connect_as) -> None:
    app = connect_as("app")
    _fails(app, "SELECT * FROM eval.ground_truth", errors.InsufficientPrivilege)


def test_agent_ro_cannot_read_eval(connect_as) -> None:
    ro = connect_as("agent_ro")
    _fails(ro, "SELECT * FROM eval.ground_truth", errors.InsufficientPrivilege)


def test_agent_ro_is_read_only(connect_as) -> None:
    ro = connect_as("agent_ro")
    for sql in (
        "INSERT INTO app.services VALUES ('x', 'core', 'team-x', '{}')",
        "UPDATE app.services SET owner_team = 'x'",
        "DELETE FROM app.services",
    ):
        # read-only transaction default and missing grants: either error proves the point
        _fails(ro, sql, (errors.ReadOnlySqlTransaction, errors.InsufficientPrivilege))


def test_agent_ro_cannot_see_dataset_tag(connect_as) -> None:
    ro = connect_as("agent_ro")
    _fails(ro, "SELECT dataset_tag FROM app.log_events LIMIT 1", errors.InsufficientPrivilege)
    ro.execute("SELECT log_id, ts, service_id, message FROM app.log_events LIMIT 1")


def test_app_cannot_see_dataset_tag(connect_as) -> None:
    app = connect_as("app")
    _fails(app, "SELECT dataset_tag FROM app.log_events LIMIT 1", errors.InsufficientPrivilege)


def test_agent_ro_settings(connect_as) -> None:
    ro = connect_as("agent_ro")
    assert ro.execute("SHOW statement_timeout").fetchone()[0] == "5s"
    assert ro.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"


def test_app_cannot_delete(connect_as) -> None:
    app = connect_as("app")
    _fails(app, "DELETE FROM app.incidents", errors.InsufficientPrivilege)


@pytest.mark.parametrize("table", ["human_reviews", "llm_calls", "tool_calls"])
def test_app_cannot_rewrite_history(connect_as, table: str) -> None:
    query = "SELECT has_table_privilege('app.' || %s, %s)"
    app = connect_as("app")
    assert app.execute(query, (table, "INSERT")).fetchone()[0]
    for change in ("UPDATE", "DELETE", "TRUNCATE"):
        assert not app.execute(query, (table, change)).fetchone()[0], change


def test_app_tables_created_unqualified_land_in_orchestration(connect_as) -> None:
    """What the LangGraph checkpointer relies on: unqualified CREATE goes to orchestration."""
    app = connect_as("app", autocommit=False)
    app.execute("CREATE TABLE probe_checkpoint_location (id int)")
    schema = app.execute(
        "SELECT table_schema FROM information_schema.tables "
        "WHERE table_name = 'probe_checkpoint_location'"
    ).fetchone()[0]
    app.rollback()
    assert schema == "orchestration"


def test_app_cannot_create_in_app_schema(connect_as) -> None:
    app = connect_as("app")
    _fails(app, "CREATE TABLE app.sneaky (id int)", errors.InsufficientPrivilege)


def test_app_can_insert_run_rows(connect_as) -> None:
    """Identity columns need no separate sequence grant for INSERT."""
    app = connect_as("app", autocommit=False)
    app.execute(
        "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom) "
        "VALUES ('INC-999999', 'probe', now(), 'SEV4', 'probe')"
    )
    app.execute(
        "INSERT INTO app.analysis_runs (run_id, incident_id, status, run_mode) "
        "VALUES (gen_random_uuid(), 'INC-999999', 'running', 'test')"
    )
    app.execute(
        "INSERT INTO app.llm_calls (task, model, cached) VALUES ('probe', 'probe-model', true)"
    )
    app.rollback()


def test_eval_role_can_read_ground_truth_but_not_write_app(connect_as) -> None:
    ev = connect_as("eval")
    ev.execute("SELECT count(*) FROM eval.ground_truth")
    _fails(ev, "DELETE FROM app.incidents", errors.InsufficientPrivilege)


def test_vector_type_resolves_for_app(connect_as) -> None:
    app = connect_as("app")
    assert app.execute("SELECT '[1,2,3]'::vector <=> '[1,2,3]'::vector").fetchone()[0] == 0
