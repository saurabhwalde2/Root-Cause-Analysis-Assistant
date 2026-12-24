"""Apply versioned schema changes to an existing database, without a rebuild or reseed.

It also adds the catalog's systems that app.services lacks, so logs can be saved for them.

    uv run rca-migrate                                          (host)
    docker compose --profile seed run --rm seed rca-migrate     (Docker)

db/init/02_schema.sql is version 1, the baseline every database starts from. Each later change
is a file `NNNN_short_name.sql` in the `migrations` folder next to this module (version 0002
upwards). Each pending file runs once, in version order, in its own transaction, as rca_owner,
and app.schema_version records it. A file that fails rolls back alone and stops the run.
"""

import argparse
import logging
import re
from pathlib import Path

import psycopg

from rca.config import get_settings
from rca.db.catalog import check_catalog, save_catalog
from rca.db.pool import connect

log = logging.getLogger(__name__)
MIGRATIONS_DIR = Path(__file__).with_name("migrations")
FILE_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
BASELINE_VERSION = 1
BASELINE_NAME = "baseline: db/init/02_schema.sql"


class MigrationError(RuntimeError):
    """A migration file breaks the naming rules, or the database is behind the shipped files."""


def find_migrations(directory: Path) -> list[tuple[int, Path]]:
    """The `.sql` files in `directory` as (version, path), in version order.

    Raises MigrationError for a badly named file, a version at or below the baseline, or two
    files with the same version.
    """
    found: dict[int, Path] = {}
    for path in sorted(directory.glob("*.sql")):
        match = FILE_NAME.match(path.name)
        if not match:
            raise MigrationError(f"{path.name}: name it NNNN_short_name.sql")
        version = int(match.group(1))
        if version <= BASELINE_VERSION:
            raise MigrationError(f"{path.name}: version 1 is the baseline; start at 0002")
        if version in found:
            raise MigrationError(f"{path.name}: version {version} is also {found[version].name}")
        found[version] = path
    return sorted(found.items())


def apply_migrations(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[int]:
    """Apply the pending migrations in `directory` on `conn` (autocommit); return their versions.

    Side effect: creates app.schema_version, with the baseline row, if it does not exist.
    """
    migrations = find_migrations(directory)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS app.schema_version ("
        " version int PRIMARY KEY,"
        " name text NOT NULL,"
        " applied_at timestamptz NOT NULL DEFAULT now())"
    )
    conn.execute(
        "INSERT INTO app.schema_version (version, name) VALUES (%s, %s) "
        "ON CONFLICT (version) DO NOTHING",
        (BASELINE_VERSION, BASELINE_NAME),
    )
    applied = {row[0] for row in conn.execute("SELECT version FROM app.schema_version")}
    done: list[int] = []
    for version, path in migrations:
        if version in applied:
            continue
        with conn.transaction():
            # The file is trusted repo content, run as written; it may hold several statements.
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO app.schema_version (version, name) VALUES (%s, %s)",
                (version, path.name),
            )
        log.info("applied migration %s", path.name)
        done.append(version)
    return done


def check_schema(conn: psycopg.Connection) -> None:
    """Raise MigrationError if the database lacks a migration this code ships with.

    A database ahead of the code passes, so the code can be rolled back on its own.
    """
    try:
        applied = {row[0] for row in conn.execute("SELECT version FROM app.schema_version")}
    except (psycopg.errors.UndefinedTable, psycopg.errors.InsufficientPrivilege):
        applied = set()  # older than migration 0008, or never migrated
    missing = [
        path.name for version, path in find_migrations(MIGRATIONS_DIR) if version not in applied
    ]
    if missing:
        raise MigrationError(
            f"the database is older than this version of the app (needs {missing[-1]}). "
            "Run rca-migrate, then start again."
        )


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-migrate`."""
    parser = argparse.ArgumentParser(
        prog="rca-migrate", description="Apply pending schema migrations."
    )
    parser.add_argument("--dir", type=Path, default=MIGRATIONS_DIR, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    with connect(get_settings(), "owner", autocommit=True) as conn:
        done = apply_migrations(conn, args.dir)
        check_catalog(conn)  # another system's database must not get our services
        save_catalog(conn)
    if done:
        print("rca-migrate applied: " + ", ".join(f"{version:04d}" for version in done))
    else:
        print("rca-migrate: schema is up to date")


if __name__ == "__main__":
    main()
