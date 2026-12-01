"""Shared fixtures: settings, database availability and connections per role."""

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from rca.config import ConfigError, Settings
from rca.data_gen.cli import generate


@pytest.fixture(scope="session")
def small_dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The scale=small dataset (seed 42), generated once per test session."""
    out = tmp_path_factory.mktemp("data_small")
    generate(42, "small", out)
    return out


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Settings from config/rca.env and .env, as the app reads them."""
    return Settings()


@pytest.fixture(scope="session")
def db_available(settings: Settings) -> bool:
    """True if the Docker database answers as the owner role."""
    try:
        with psycopg.connect(settings.dsn("owner"), connect_timeout=3):
            return True
    except (psycopg.OperationalError, ConfigError):
        return False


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
