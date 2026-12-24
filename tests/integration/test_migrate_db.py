"""rca-migrate and Repository.transaction against the Docker database."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest

from rca.db.migrate import apply_migrations, main
from rca.db.repositories import Repository
from rca.taxonomy import ServiceId

pytestmark = pytest.mark.integration
PROBE_VERSION = 9999
PROBE_TABLE = "app.zz_migrate_probe"  # written out in each statement: SQL stays literal


def test_migrations_apply_once_in_order_and_a_failed_one_rolls_back(
    connect_as, tmp_path: Path
) -> None:
    owner = connect_as("owner")
    (tmp_path / "9999_probe.sql").write_text(
        "CREATE TABLE app.zz_migrate_probe (id int);", encoding="utf-8"
    )
    try:
        assert apply_migrations(owner, tmp_path) == [PROBE_VERSION]
        assert apply_migrations(owner, tmp_path) == []  # already applied: nothing runs
        versions = [row[0] for row in owner.execute("SELECT version FROM app.schema_version")]
        assert 1 in versions and PROBE_VERSION in versions
        owner.execute("SELECT * FROM app.zz_migrate_probe")  # the file really ran
    finally:
        owner.execute("DROP TABLE IF EXISTS app.zz_migrate_probe")
        owner.execute("DELETE FROM app.schema_version WHERE version = %s", (PROBE_VERSION,))

    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "9999_broken.sql").write_text(
        "CREATE TABLE app.zz_migrate_probe (id int); SELECT no_such_column FROM app.services;",
        encoding="utf-8",
    )
    with pytest.raises(psycopg.errors.UndefinedColumn):
        apply_migrations(owner, broken)
    exists = owner.execute("SELECT to_regclass(%s)", (PROBE_TABLE,)).fetchone()[0]
    recorded = owner.execute(
        "SELECT 1 FROM app.schema_version WHERE version = %s", (PROBE_VERSION,)
    ).fetchall()
    assert exists is None and recorded == []  # the whole file rolled back, unrecorded


def test_a_transaction_that_fails_stores_nothing(connect_as) -> None:
    app = connect_as("app")

    @contextmanager
    def connect() -> Iterator[psycopg.Connection]:
        yield app

    repo = Repository(connect)
    incident = {
        "incident_id": "INC-999901",
        "title": "rollback probe",
        "symptom": "never stored",
        "severity": "SEV4",
        "reported_at": "2026-11-02T10:41:00Z",
        "affected_services": [],
    }
    with pytest.raises(RuntimeError), repo.transaction():
        repo.create_incident(incident)
        assert repo.get_incident("INC-999901") is not None  # visible inside the transaction
        raise RuntimeError("crash before commit")
    assert repo.get_incident("INC-999901") is None


def test_every_foreign_key_has_an_index(connect_as) -> None:
    # Without one, deleting the row it points at reads the whole table.
    with connect_as("owner") as owner:
        missing = owner.execute(
            "SELECT c.conrelid::regclass::text, a.attname FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
            "WHERE c.contype = 'f' AND NOT EXISTS (SELECT 1 FROM pg_index i "
            "  WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])"
        ).fetchall()
    assert missing == []


def test_rca_migrate_adds_the_systems_the_database_lacks(connect_as) -> None:
    owner = connect_as("owner")
    owner.execute("DELETE FROM app.services WHERE service_id = 'unlisted-system'")
    main([])
    stored = {row[0] for row in owner.execute("SELECT service_id FROM app.services")}
    assert stored == {service.value for service in ServiceId}
