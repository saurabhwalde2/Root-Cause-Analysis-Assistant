"""The API refuses to start on a database that is behind its code."""

from pathlib import Path

import pytest

from rca.config import Settings
from rca.db import migrate
from rca.db.migrate import MigrationError, check_schema
from rca.services.deps import build_deps

pytestmark = pytest.mark.integration


def test_the_api_role_can_read_the_version_but_not_change_it(connect_as) -> None:
    app = connect_as("app")
    check_schema(app)  # an up-to-date database passes
    rights = "SELECT has_table_privilege('app.schema_version', 'INSERT, UPDATE, DELETE')"
    assert app.execute(rights).fetchone()[0] is False


def test_startup_names_the_missing_migration_and_the_command(
    monkeypatch, settings: Settings, require_db: None
) -> None:
    monkeypatch.setattr(migrate, "find_migrations", lambda _: [(9999, Path("9999_newer.sql"))])
    with pytest.raises(MigrationError, match=r"9999_newer\.sql.*rca-migrate"):
        build_deps(settings, use_llm=False)


@pytest.mark.parametrize(
    "older",
    ["REVOKE SELECT ON app.schema_version FROM rca_app", "DROP TABLE app.schema_version"],
)
def test_a_database_that_cannot_tell_its_version_is_refused(connect_as, older: str) -> None:
    conn = connect_as("owner", autocommit=False)
    try:
        conn.execute(older)
        conn.execute("SET LOCAL ROLE rca_app")
        with pytest.raises(MigrationError, match="rca-migrate"):
            check_schema(conn)
    finally:
        conn.rollback()


def test_a_database_ahead_of_the_code_is_accepted(connect_as) -> None:
    conn = connect_as("owner", autocommit=False)
    try:
        conn.execute("INSERT INTO app.schema_version (version, name) VALUES (9998, 'newer')")
        check_schema(conn)  # so the code can be rolled back without touching the database
    finally:
        conn.rollback()
