"""Shared fixtures: settings, the test database and connections per role.

Tests never use the demo database. They run against `rca_test` on the same server, which the
first database test builds and loads with the medium IT dataset. To rebuild it, drop it:

    docker compose exec db sh -c 'dropdb -U "$POSTGRES_USER" rca_test'
"""

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from rca.config import ConfigError, Settings, get_settings
from rca.data_gen.cli import generate
from rca.data_gen.seed import load
from rca.db.catalog import save_catalog
from rca.db.migrate import apply_migrations

TEST_DB = "rca_test"
DB_INIT = Path(__file__).resolve().parents[1] / "db" / "init"
# Before any settings are read: an environment variable wins over .env and config/rca.env.
os.environ["POSTGRES_DB"] = TEST_DB
get_settings.cache_clear()


@pytest.fixture(scope="session", params=["it", "shop"])
def small_dataset(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The scale=small dataset (seed 42) of each simulated system, generated once per session."""
    out = tmp_path_factory.mktemp(f"data_small_{request.param}")
    generate(42, "small", out, request.param)
    return out


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Settings from config/rca.env and .env, as the app reads them."""
    return Settings()


def _build_test_database(settings: Settings, server: psycopg.Connection, data: Path) -> None:
    """Create `rca_test` with the schema, grants and medium dataset, replacing a partial one."""
    name = sql.Identifier(TEST_DB)
    server.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(name))
    server.execute(sql.SQL("CREATE DATABASE {}").format(name))
    with psycopg.connect(settings.dsn("owner")) as conn:
        for script in sorted(DB_INIT.glob("*.sql")):
            conn.execute(script.read_text(encoding="utf-8"))
    generate(42, "medium", data)
    load(data)


@pytest.fixture(scope="session")
def db_available(settings: Settings, tmp_path_factory: pytest.TempPathFactory) -> bool:
    """True if the Docker database server answers; builds or migrates `rca_test` if needed.

    With REQUIRE_DB=1, as on GitHub, an unreachable server is an error and nothing is skipped.
    """
    assert settings.postgres_db == get_settings().postgres_db == TEST_DB
    try:
        owner = settings.dsn("owner")
        server = psycopg.connect(owner, dbname="postgres", autocommit=True, connect_timeout=3)
    except (psycopg.OperationalError, ConfigError):
        if os.environ.get("REQUIRE_DB") == "1":
            raise
        return False
    with server:
        exists = server.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,)
        ).fetchone()
        ready = False
        if exists:
            with psycopg.connect(owner) as conn:
                # Written last, so a build that was interrupted has no such table.
                ready = conn.execute("SELECT to_regclass('app.schema_version')").fetchone()[0]
        if not ready:
            _build_test_database(settings, server, tmp_path_factory.mktemp("data_medium"))
    with psycopg.connect(owner, autocommit=True) as conn:
        apply_migrations(conn)
        save_catalog(conn)  # as rca-migrate does
    return True


@pytest.fixture
def require_db(db_available: bool) -> None:
    """Skip the test when the database is not reachable."""
    if not db_available:
        pytest.skip("database not reachable (docker compose up -d db) or .env passwords missing")


@pytest.fixture
def connect_as(settings: Settings, require_db: None) -> Iterator:
    """Open connections as a given role; every connection is closed after the test."""
    opened: list[psycopg.Connection] = []

    def _open(role: str, autocommit: bool = True) -> psycopg.Connection:
        """A connection as `role`, closed when the test ends."""
        conn = psycopg.connect(settings.dsn(role), autocommit=autocommit, connect_timeout=5)
        opened.append(conn)
        return conn

    yield _open
    for conn in opened:
        conn.close()
