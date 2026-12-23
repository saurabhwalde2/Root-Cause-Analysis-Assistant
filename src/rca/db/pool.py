"""Connection pools, one per database role.

The API holds two pools: `app` (rca_app, read/write on its own tables) and `agent_ro`
(rca_agent_ro, read-only, used only by agent tools). The owner and eval roles are used by
one-off jobs, which open a single connection with `connect()`.
"""

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

import psycopg
from pgvector.psycopg import register_vector
from psycopg_pool import ConnectionPool

from rca.config import Settings

log = logging.getLogger(__name__)
Role = Literal["owner", "app", "agent_ro", "eval"]
API_LOCK = 0x726361  # "rca": the advisory lock an API process holds on its database


class AlreadyRunning(RuntimeError):
    """Another API process is using this database."""


def _configure(conn: psycopg.Connection) -> None:
    """Register the pgvector type on each new pooled connection."""
    register_vector(conn)


def make_pool(
    settings: Settings,
    role: Literal["app", "agent_ro"],
    max_size: int = 5,
    autocommit: bool = False,
) -> ConnectionPool:
    """Open a pool for `role`; raises if the database is unreachable within 10 s."""
    pool = ConnectionPool(
        settings.dsn(role),
        min_size=1,
        max_size=max_size,
        kwargs={"autocommit": autocommit},
        configure=_configure,
        check=ConnectionPool.check_connection,  # drop connections that died with a DB restart
        timeout=settings.db_wait_s,
        open=False,
        name=f"rca-{role}",
    )
    pool.open(wait=True, timeout=10)
    return pool


def claim_database(settings: Settings, wait_s: float = 10.0) -> psycopg.Connection:
    """Make this the only API process on the database; close the connection to let go.

    Its run and review locks and its limits live in memory, so a second process could analyse
    or review the same incident twice. Waits up to `wait_s` for a process that is stopping,
    then raises AlreadyRunning.
    """
    conn = psycopg.connect(settings.dsn("app"), autocommit=True, connect_timeout=5)
    give_up_at = time.monotonic() + wait_s
    while not conn.execute("SELECT pg_try_advisory_lock(%s)", (API_LOCK,)).fetchone()[0]:
        if time.monotonic() >= give_up_at:
            conn.close()
            raise AlreadyRunning(
                f"another API process is using the database {settings.postgres_db!r}; "
                "stop it first, only one may run"
            )
        time.sleep(0.2)
    return conn


class DatabaseClaim:
    """The lock of `claim_database`, checked while the API runs: a database restart drops it."""

    def __init__(self, settings: Settings) -> None:
        """Take the lock; raises AlreadyRunning if another process keeps it."""
        self._settings = settings
        self._lock = threading.Lock()  # two health checks at once must not both take it back
        self.connection = claim_database(settings)

    def held(self) -> bool:
        """Whether this process has the lock; one that was lost is taken back if it is free.

        Raises psycopg.OperationalError while the database cannot be reached.
        """
        with self._lock:
            try:
                self.connection.execute("SELECT 1")
                return True
            except psycopg.OperationalError:  # the lock ended with its connection
                self.connection.close()
            try:
                self.connection = claim_database(self._settings, wait_s=0)
            except AlreadyRunning:
                log.error("another API process took the database after a restart; stop one of them")
                return False
            log.warning("the database lock was lost, probably in a restart, and taken back")
            return True

    def close(self) -> None:
        """Let another process have the database."""
        self.connection.close()


@contextmanager
def connect(
    settings: Settings, role: Role, autocommit: bool = False
) -> Iterator[psycopg.Connection]:
    """Yield a single connection as `role` (for seed jobs, eval and tests); closes it after."""
    with psycopg.connect(settings.dsn(role), autocommit=autocommit, connect_timeout=5) as conn:
        if role != "owner":
            register_vector(conn)
        yield conn
