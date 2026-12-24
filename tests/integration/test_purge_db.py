"""rca-purge against the test database. Every test that deletes rolls its changes back."""

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from rca.db import purge

pytestmark = pytest.mark.integration
LIMITS = {"checkpoints": 7, "runs": 90, "cache": 30, "imported": 60}
NO_IMPORTED = {**LIMITS, "imported": None}


@pytest.fixture
def owner(connect_as) -> Iterator[psycopg.Connection]:
    """An owner connection whose changes are rolled back."""
    conn = connect_as("owner", autocommit=False)
    yield conn
    conn.rollback()


def add_ticket(conn: psycopg.Connection, number: int, age: int, imported: bool = True) -> str:
    """A ticket reported `age` days ago."""
    incident_id = f"INC-{number}"
    conn.execute(
        "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
        "external_ref) VALUES (%s, 'Slow', now() - make_interval(days => %s), 'SEV3', 'Slow', %s)",
        (incident_id, age, f"my-system:{number}" if imported else None),
    )
    return incident_id


def test_pasted_logs_go_by_the_day_they_were_pasted(owner) -> None:
    ticket = add_ticket(owner, 990001, age=1, imported=False)
    for age in (59, 61):
        paste_id = owner.execute(
            "INSERT INTO app.pasted_logs (incident_id, text_hash, lines, without_time, pasted_by, "
            "pasted_at) VALUES (%s, %s, 1, 0, 'ops-1', now() - make_interval(days => %s)) "
            "RETURNING paste_id",
            (ticket, str(age), age),
        ).fetchone()[0]
        owner.execute(
            "INSERT INTO app.log_events (ts, service_id, level, message, paste_id) "
            "SELECT now(), min(service_id), 'ERROR', 'x', %s FROM app.services",
            (paste_id,),
        )
    left = "SELECT count(*) FROM app.log_events WHERE paste_id IN (SELECT paste_id FROM "
    left += "app.pasted_logs WHERE incident_id = %s)"
    assert purge.purge(owner, NO_IMPORTED, apply=True)["pasted logs"] == 0
    assert purge.purge(owner, LIMITS, apply=True)["pasted logs"] == 1
    assert owner.execute(left, (ticket,)).fetchone()[0] == 1


def add_run(
    conn: psycopg.Connection,
    incident_id: str,
    age: int,
    status: str = "completed",
    reviewed: bool = False,
) -> str:
    """A run from `age` days ago with one step and one checkpoint row in each table."""
    run_id = str(uuid.uuid4())
    finished = age if status in ("completed", "failed") else None
    conn.execute(
        "INSERT INTO app.analysis_runs (run_id, incident_id, run_mode, status, started_at, "
        "finished_at) VALUES (%s, %s, 'test', %s, now() - make_interval(days => %s), "
        "now() - make_interval(days => %s))",
        (run_id, incident_id, status, age, finished),
    )
    conn.execute(
        "INSERT INTO app.agent_steps (run_id, agent_name, status) VALUES (%s, 'intake', 'ok')",
        (run_id,),
    )
    if reviewed:
        conn.execute(
            "INSERT INTO app.human_reviews (run_id, reviewer, decision) "
            "VALUES (%s, 'local-user', 'approved')",
            (run_id,),
        )
    conn.execute(
        "INSERT INTO orchestration.checkpoints (thread_id, checkpoint_id, checkpoint) "
        "VALUES (%s, '1', '{}')",
        (run_id,),
    )
    conn.execute(
        "INSERT INTO orchestration.checkpoint_blobs (thread_id, channel, version, type) "
        "VALUES (%s, 'c', '1', 'empty')",
        (run_id,),
    )
    conn.execute(
        "INSERT INTO orchestration.checkpoint_writes (thread_id, checkpoint_id, task_id, idx, "
        "channel, blob) VALUES (%s, '1', 't', 0, 'c', '')",
        (run_id,),
    )
    return run_id


def add_logs(conn: psycopg.Connection, age: int, imported: bool = True) -> int:
    """One log line and one change from `age` days ago; the log line's ID."""
    import_id = None
    if imported:
        import_id = conn.execute(
            "INSERT INTO app.imports (kind, source, file_sha256) VALUES ('logs', 'my-system', '') "
            "RETURNING import_id"
        ).fetchone()[0]
    log_id = conn.execute(
        "INSERT INTO app.log_events (ts, service_id, level, message, import_id) "
        "SELECT now() - make_interval(days => %s), min(service_id), 'INFO', 'ok', %s "
        "FROM app.services RETURNING log_id",
        (age, import_id),
    ).fetchone()[0]
    details = '{"external_id": "REL-1", "source": "my-system"}' if imported else "{}"
    conn.execute(
        "INSERT INTO app.change_events (change_id, ts, service_id, change_type, details) "
        "SELECT %s, now() - make_interval(days => %s), min(service_id), 'deploy', %s "
        "FROM app.services",
        (f"CHG-{log_id}", age, details),
    )
    return log_id


def runs_left(conn: psycopg.Connection, *run_ids: str) -> list[bool]:
    """Whether each run is still stored."""
    stored = {row[0] for row in conn.execute("SELECT run_id::text FROM app.analysis_runs")}
    return [run_id in stored for run_id in run_ids]


def states_left(conn: psycopg.Connection, run_id: str) -> int:
    """How many of the three checkpoint tables still hold the run."""
    return conn.execute(
        "SELECT (SELECT count(*) FROM orchestration.checkpoints WHERE thread_id = %(id)s) "
        "+ (SELECT count(*) FROM orchestration.checkpoint_blobs WHERE thread_id = %(id)s) "
        "+ (SELECT count(*) FROM orchestration.checkpoint_writes WHERE thread_id = %(id)s)",
        {"id": run_id},
    ).fetchone()[0]


def test_old_unreviewed_runs_go_and_the_others_stay(owner) -> None:
    ticket = add_ticket(owner, 990001, age=200, imported=False)
    old = add_run(owner, ticket, 91)
    failed = add_run(owner, ticket, 91, "failed")
    recent = add_run(owner, ticket, 89)
    reviewed = add_run(owner, ticket, 91, reviewed=True)
    waiting = add_run(owner, ticket, 91, "awaiting_review")
    running = add_run(owner, ticket, 91, "running")
    purge.purge(owner, NO_IMPORTED, apply=True)
    assert runs_left(owner, old, failed) == [False, False]
    assert runs_left(owner, recent, reviewed, waiting, running) == [True] * 4
    steps = owner.execute("SELECT 1 FROM app.agent_steps WHERE run_id = %s", (old,)).fetchall()
    assert steps == []


def test_checkpoints_go_once_a_run_is_finished_for_a_week(owner) -> None:
    ticket = add_ticket(owner, 990001, age=200, imported=False)
    finished = add_run(owner, ticket, 8)
    recent = add_run(owner, ticket, 6)
    waiting = add_run(owner, ticket, 80, "awaiting_review")
    purge.purge(owner, NO_IMPORTED, apply=True)
    assert [states_left(owner, run) for run in (finished, recent, waiting)] == [0, 3, 3]
    assert runs_left(owner, finished) == [True]


def test_old_model_answers_go(owner) -> None:
    owner.execute(
        "INSERT INTO app.llm_cache (cache_key, model, response, created_at) VALUES "
        "('old', 'm', '{}', now() - interval '31 days'), "
        "('new', 'm', '{}', now() - interval '29 days')"
    )
    purge.purge(owner, NO_IMPORTED, apply=True)
    keys = owner.execute("SELECT cache_key FROM app.llm_cache WHERE model = 'm'").fetchall()
    assert keys == [("new",)]


@pytest.mark.parametrize("status", ["running", "awaiting_review"])
def test_pasted_logs_stay_while_a_run_needs_them(owner, status: str) -> None:
    ticket = add_ticket(owner, 990001, age=61, imported=False)
    add_run(owner, ticket, age=61, status=status)
    owner.execute(
        "INSERT INTO app.pasted_logs (incident_id, text_hash, lines, without_time, pasted_by, "
        "pasted_at) VALUES (%s, 'h', 1, 0, 'ops-1', now() - make_interval(days => 61))",
        (ticket,),
    )
    assert purge.purge(owner, LIMITS, apply=True)["pasted logs"] == 0


def test_an_expired_imported_ticket_goes_with_everything_about_it(owner) -> None:
    ticket = add_ticket(owner, 990001, age=61)
    reviewed_yesterday = add_run(owner, ticket, 1, reviewed=True)
    owner.execute(
        "INSERT INTO app.kb_drafts (incident_id, title, symptoms, cause, fix, created_by) "
        "VALUES (%s, 't', 's', 'c', 'f', 'local-user')",
        (ticket,),
    )
    kept = add_ticket(owner, 990002, age=59)
    purge.purge(owner, LIMITS, apply=True)
    stored = owner.execute(
        "SELECT incident_id FROM app.incidents WHERE incident_id = ANY(%s)", ([ticket, kept],)
    ).fetchall()
    assert stored == [(kept,)]
    assert runs_left(owner, reviewed_yesterday) == [False]
    assert states_left(owner, reviewed_yesterday) == 0
    drafts = owner.execute("SELECT 1 FROM app.kb_drafts WHERE incident_id = %s", (ticket,))
    assert drafts.fetchall() == []


def test_an_expired_ticket_waiting_for_review_stays_and_is_reported(owner) -> None:
    ticket = add_ticket(owner, 990001, age=61)
    waiting = add_run(owner, ticket, 50, "awaiting_review")
    finished = add_run(owner, ticket, 50, reviewed=True)
    typed_in = add_ticket(owner, 990002, age=61, imported=False)
    before = purge.kept(owner, NO_IMPORTED)
    purge.purge(owner, LIMITS, apply=True)
    assert runs_left(owner, waiting, finished) == [True, True]
    assert states_left(owner, waiting) == 3
    assert owner.execute(
        "SELECT count(*) FROM app.incidents WHERE incident_id = ANY(%s)", ([ticket, typed_in],)
    ).fetchone() == (2,)
    assert before == {}
    assert purge.kept(owner, LIMITS) == {
        "expired imported tickets with a run in progress or waiting for review": 1,
        "tickets of the same age that were typed in, not imported": 1,
    }


def test_only_old_imported_logs_and_changes_go(owner) -> None:
    old, recent = add_logs(owner, 61), add_logs(owner, 59)
    demo = add_logs(owner, 61, imported=False)

    def left() -> list[tuple]:
        """The IDs still stored, as (log line, its change)."""
        return owner.execute(
            "SELECT l.log_id, c.change_id FROM app.log_events l "
            "FULL JOIN app.change_events c ON c.change_id = 'CHG-' || l.log_id "
            "WHERE l.log_id = ANY(%(ids)s) OR c.change_id = ANY(%(changes)s) ORDER BY 1",
            {"ids": [old, recent, demo], "changes": [f"CHG-{n}" for n in (old, recent, demo)]},
        ).fetchall()

    purge.purge(owner, NO_IMPORTED, apply=True)
    assert len(left()) == 3
    purge.purge(owner, LIMITS, apply=True)
    assert left() == [(n, f"CHG-{n}") for n in (recent, demo)]


def test_the_list_deletes_nothing_and_matches_what_is_deleted(owner) -> None:
    ticket = add_ticket(owner, 990001, age=61)
    runs = [add_run(owner, ticket, 1), add_run(owner, ticket, 95, reviewed=True)]
    add_logs(owner, 61)
    listed = purge.purge(owner, LIMITS, apply=False)
    assert runs_left(owner, *runs) == [True, True]
    assert listed["finished runs"] >= 2
    assert listed["workflow checkpoint rows"] >= 6
    assert purge.purge(owner, LIMITS, apply=True) == listed
    assert set(purge.purge(owner, LIMITS, apply=False).values()) == {0}


def test_a_database_the_api_never_used_has_no_checkpoint_tables(owner) -> None:
    owner.execute(
        "DROP TABLE orchestration.checkpoints, orchestration.checkpoint_blobs, "
        "orchestration.checkpoint_writes"
    )
    assert purge.purge(owner, LIMITS, apply=True)["workflow checkpoint rows"] == 0


def test_the_output_names_the_systems_the_data_came_from(owner) -> None:
    for kind in ("logs", "changes"):
        owner.execute(
            "INSERT INTO app.imports (kind, source, file_sha256) VALUES (%s, 'shop-logs', 'x')",
            (kind,),
        )
    assert purge.imported_from(owner) == "imported data: shop-logs"


def test_the_command_lists_by_default_on_a_read_only_connection(
    require_db, monkeypatch, capsys
) -> None:
    seen = []
    real = purge.purge

    def spy(conn: psycopg.Connection, limits: dict, apply: bool) -> dict[str, int]:
        """Note how the command calls purge."""
        seen.append((conn.read_only, limits, apply))
        return real(conn, limits, apply)

    monkeypatch.setattr(purge, "purge", spy)
    purge.main([])
    assert seen == [(True, NO_IMPORTED, False)]
    out = capsys.readouterr().out
    assert "database rca_test, no imported data" in out
    assert "imported data: not checked" in out
    assert "Nothing was deleted" in out


@pytest.mark.parametrize("value", ["0", "-1", "x", "40000"])
def test_the_command_refuses_a_limit_that_is_not_a_sensible_number_of_days(value, capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        purge.main(["--imported-days", value])
    assert stop.value.code == 2
    assert "--imported-days" in capsys.readouterr().err
