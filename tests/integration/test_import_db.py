"""rca-import against the test database. Every test rolls its changes back."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from rca.data_gen.seed import clear_tables
from rca.db.catalog import check_catalog, save_catalog
from rca.importing import cli, load
from rca.importing.load import (
    ImportRefused,
    documents_plan,
    import_changes,
    import_incidents,
    import_logs,
    read_documents,
)
from rca.importing.mapping import ChangeExport, IncidentExport, LogExport, Mapping
from rca.schemas.tools import ErrorSummaryArgs, QueryLogsArgs
from rca.taxonomy import CatalogError
from rca.tools import log_tools

pytestmark = pytest.mark.integration
SECRET = b"test-secret"
START = datetime(2025, 3, 1, 10, tzinfo=UTC)  # far from the seeded incidents
MAPPING = Mapping(
    source="my-system",
    logs=LogExport(
        format="jsonl",
        columns={
            "ts": "ts",
            "service": "app",
            "level": "lvl",
            "message": "msg",
            "correlation_id": "trace",
        },
    ),
    changes=ChangeExport(
        format="json", columns={"id": "id", "ts": "ts", "service": "app", "type": "kind"}
    ),
    incidents=IncidentExport(
        format="json",
        columns={
            "id": "id",
            "title": "title",
            "symptom": "text",
            "severity": "sev",
            "reported_at": "ts",
        },
    ),
)


@pytest.fixture
def owner(connect_as) -> Iterator[psycopg.Connection]:
    """An owner connection with the catalog stored, whose changes are rolled back."""
    conn = connect_as("owner", autocommit=False)
    save_catalog(conn)
    yield conn
    conn.rollback()


def write_logs(path: Path, count: int) -> Path:
    """`count` error lines, one a second, all in one trace."""
    lines = [
        {
            "ts": (START + timedelta(seconds=n)).isoformat(),
            "app": "payment-service",
            "lvl": "ERROR",
            "msg": f"charge {n} failed for customer.one@example.com",
            "trace": "4bf92f3577b34da6",
        }
        for n in range(count)
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    return path


def write_tickets(path: Path, count: int) -> Path:
    """`count` tickets, OPS-0 onwards."""
    ticket = {"title": "Down", "text": "It is down", "sev": "SEV2", "ts": START.isoformat()}
    path.write_text(json.dumps([{**ticket, "id": f"OPS-{n}"} for n in range(count)]), "utf-8")
    return path


def add_incident(conn: psycopg.Connection, incident_id: str, ref: str | None = None) -> None:
    """Store an incident as the form does, or as an import does if `ref` is given."""
    conn.execute(
        "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
        "external_ref) VALUES (%s, 'Down', %s, 'SEV3', 'It is down', %s)",
        (incident_id, START, ref),
    )


def imported_numbers(conn: psycopg.Connection) -> list[str]:
    """The incident IDs given to imported tickets."""
    rows = conn.execute(
        "SELECT incident_id FROM app.incidents WHERE external_ref IS NOT NULL ORDER BY 1"
    )
    return [incident_id for (incident_id,) in rows]


def count(conn: psycopg.Connection) -> int:
    """How many log lines are stored."""
    return conn.execute("SELECT count(*) FROM app.log_events").fetchone()[0]


def test_logs_load_once_and_the_log_tools_read_them(owner, tmp_path: Path) -> None:
    before = count(owner)
    path = write_logs(tmp_path / "logs.jsonl", 5)
    dry = import_logs(owner, path, MAPPING, SECRET, dry_run=True)
    assert (dry.loaded, dry.known, count(owner)) == (5, 0, before)
    assert import_logs(owner, path, MAPPING, SECRET).loaded == 5
    again = import_logs(owner, path, MAPPING, SECRET)
    assert (again.loaded, again.known) == (0, 5)
    grown = import_logs(owner, write_logs(path, 7), MAPPING, SECRET)  # a longer export of the same
    assert (grown.loaded, grown.known, count(owner)) == (2, 5, before + 7)

    service, trace_id, message = owner.execute(
        "SELECT service_id, correlation_id, message FROM app.log_events WHERE ts = %s", (START,)
    ).fetchone()
    assert "customer.one" not in message
    window = QueryLogsArgs(service=service, start=START, end=START + timedelta(hours=1))
    lines = log_tools.query_logs(window, owner)
    assert [line.correlation_id for line in lines] == [trace_id] * 7
    assert owner.execute(
        "SELECT rows_read, rows_loaded, rows_known FROM app.imports ORDER BY import_id DESC LIMIT 1"
    ).fetchone() == (7, 2, 5)


def test_a_refused_file_stores_nothing(owner, tmp_path: Path) -> None:
    before = count(owner)
    path = write_logs(tmp_path / "logs.jsonl", 10)
    path.write_text(path.read_text(encoding="utf-8") + "\nnot json", encoding="utf-8")
    with pytest.raises(ImportRefused), owner.transaction():
        import_logs(owner, path, MAPPING, SECRET)
    assert count(owner) == before
    assert owner.execute("SELECT count(*) FROM app.imports").fetchone()[0] == 0


def test_changes_and_tickets_load_once(owner, tmp_path: Path) -> None:
    path = tmp_path / "rows.json"
    row = {"id": "REL-1", "ts": START.isoformat(), "app": "order-service", "kind": "deploy"}
    path.write_text(json.dumps([row, row]), encoding="utf-8")
    first = import_changes(owner, path, MAPPING, SECRET)
    assert (first.loaded, first.known) == (1, 1)
    assert import_changes(owner, path, MAPPING, SECRET).loaded == 0

    write_tickets(path, 2)
    assert import_incidents(owner, path, MAPPING, SECRET).loaded == 2
    assert import_incidents(owner, path, MAPPING, SECRET).known == 2
    assert owner.execute(
        "SELECT incident_id, external_ref, status FROM app.incidents "
        "WHERE external_ref IS NOT NULL ORDER BY 1"
    ).fetchall() == [
        ("INC-1001", "my-system:OPS-0", "open"),
        ("INC-1002", "my-system:OPS-1", "open"),
    ]


def test_a_high_typed_number_does_not_stop_imports(owner, tmp_path: Path) -> None:
    add_incident(owner, "INC-999999")
    add_incident(owner, "INC-1002")
    path = write_tickets(tmp_path / "tickets.json", 2)
    assert import_incidents(owner, path, MAPPING, SECRET).loaded == 2
    assert import_incidents(owner, path, MAPPING, SECRET).known == 2
    grown = import_incidents(owner, write_tickets(path, 3), MAPPING, SECRET)
    assert (grown.loaded, grown.known) == (1, 2)
    assert imported_numbers(owner) == ["INC-1001", "INC-1003", "INC-1004"]


def test_numbers_start_again_after_an_import_reached_the_last_one(owner, tmp_path: Path) -> None:
    add_incident(owner, "INC-999998", "my-system:OLD-1")  # as an earlier import stored it
    path = write_tickets(tmp_path / "tickets.json", 2)
    assert import_incidents(owner, path, MAPPING, SECRET).loaded == 2
    assert imported_numbers(owner) == ["INC-1001", "INC-999998", "INC-999999"]


def test_an_import_with_no_number_left_says_so(
    owner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(load, "LAST_NUMBER", 1002)
    path = write_tickets(tmp_path / "tickets.json", 3)
    with pytest.raises(ImportRefused, match="no free INC- number"), owner.transaction():
        import_incidents(owner, path, MAPPING, SECRET)
    assert imported_numbers(owner) == []


def test_the_demo_loader_will_not_wipe_imported_data(owner, tmp_path: Path) -> None:
    import_logs(owner, write_logs(tmp_path / "logs.jsonl", 3), MAPPING, SECRET)
    stored = count(owner)
    with pytest.raises(CatalogError, match="holds imported data"):
        clear_tables(owner)
    assert count(owner) == stored


def test_a_database_with_other_services_is_refused(owner) -> None:
    save_catalog(owner)  # writing the same catalog again is allowed
    check_catalog(owner)
    owner.execute("INSERT INTO app.services VALUES ('their-service', 'core', 'team-x', '{}')")
    with pytest.raises(CatalogError, match="their-service"):
        check_catalog(owner)


def test_too_many_different_messages_ask_for_a_review(
    owner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import_logs(owner, write_logs(tmp_path / "logs.jsonl", 3), MAPPING, SECRET)
    args = ErrorSummaryArgs(start=START, end=START + timedelta(minutes=1))
    for limit, cut in ((3, False), (2, True)):
        monkeypatch.setattr(log_tools, "MESSAGE_SCAN_LIMIT", limit)
        summary = log_tools.get_error_summary(args, owner, baseline_min=120)
        assert (len(summary.messages), summary.truncated) == (limit, cut)


def test_the_runbook_plan_lists_removals(owner, settings, tmp_path: Path) -> None:
    (tmp_path / "one.md").write_text(
        "---\ndoc_id: RB-NEW-01\ndoc_type: runbook\ntitle: New\n---\n## Fix\nDo it.\n",
        encoding="utf-8",
    )
    stored = owner.execute("SELECT count(*) FROM kb.documents WHERE doc_type <> 'learned'")
    plan = documents_plan(owner, read_documents(tmp_path), settings)
    assert plan["written"] == ["RB-NEW-01"]
    assert len(plan["removed"]) == stored.fetchone()[0]


def test_a_dry_run_of_the_command_stores_nothing(
    connect_as, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mapping = tmp_path / "mapping.toml"
    mapping.write_text(
        'source = "my-system"\n[logs]\nformat = "jsonl"\n[logs.columns]\n'
        'ts = "ts"\nservice = "app"\nlevel = "lvl"\nmessage = "msg"\n',
        encoding="utf-8",
    )
    logs = write_logs(tmp_path / "logs.jsonl", 4)
    conn = connect_as("owner")
    before = count(conn)
    cli.main(["--mapping", str(mapping), "--logs", str(logs), "--dry-run"])
    output = capsys.readouterr().out
    assert "4 rows read, 4 would be new" in output and "nothing was stored" in output
    assert "customer.one" not in output
    assert count(conn) == before
    with pytest.raises(SystemExit, match="needs a mapping file"):
        cli.main(["--mapping", str(mapping), "--changes", str(logs), "--dry-run"])


@pytest.mark.parametrize("role", ["app", "agent_ro"])
def test_other_roles_cannot_read_the_import_columns(connect_as, role: str) -> None:
    conn = connect_as(role)
    for sql in ("SELECT source_key FROM app.log_events LIMIT 1", "SELECT * FROM app.imports"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql)


def test_the_same_change_number_from_two_systems_is_kept_twice(owner, tmp_path: Path) -> None:
    path = tmp_path / "changes.json"
    row = {"id": "CHG-990311", "ts": START.isoformat(), "app": "order-service", "kind": "deploy"}
    path.write_text(json.dumps([row]), encoding="utf-8")
    other = MAPPING.model_copy(update={"source": "other-system"})
    assert import_changes(owner, path, MAPPING, SECRET).loaded == 1
    assert import_changes(owner, path, other, SECRET).loaded == 1
    for mapping in (MAPPING, other):  # a repeat adds nothing, whichever system came first
        again = import_changes(owner, path, mapping, SECRET)
        assert (again.loaded, again.known) == (0, 1)
    stored = owner.execute(
        "SELECT change_id, details->>'source' FROM app.change_events WHERE ts = %s", (START,)
    ).fetchall()
    ids = {source: change_id for change_id, source in stored}
    assert len(stored) == 2 and ids["my-system"] == "CHG-990311"
    assert ids["other-system"] != "CHG-990311" and ids["other-system"][4:].isdigit()
