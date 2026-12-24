"""`rca-purge`: list the data that is past its time limit and, with --apply, delete it.

    uv run rca-purge                                                  (host, lists only)
    docker compose --profile seed run --rm seed rca-purge             (Docker, lists only)
    docker compose --profile seed run --rm seed rca-purge --apply     (deletes)

Runs as rca_owner, because the API's role cannot delete. Everything is deleted in one
transaction. Never touched: runs in progress or waiting for review, demo logs, demo tickets and
the knowledge base. Imported data is only looked at when --imported-days is given; its age is
its own date (when a line was logged, a ticket reported), not the date of the import. Pasted
logs go with it, by the day they were pasted, but stay while their incident has such a run.
"""

import argparse
import sys

import psycopg

from rca.config import ConfigError, get_settings
from rca.db.pool import connect

MAX_DAYS = 36_500

# Each rule is the end of a statement, used both to count and to delete, so the list always
# matches the deletion. A limit of None makes its comparison NULL, which matches nothing.
_NO_OPEN_RUN = (
    "NOT EXISTS (SELECT 1 FROM app.analysis_runs a WHERE a.incident_id = i.incident_id "
    "AND a.status IN ('running', 'awaiting_review'))"
)
_EXPIRED = (
    "i.external_ref IS NOT NULL AND i.reported_at < now() - make_interval(days => %(imported)s) "
    "AND " + _NO_OPEN_RUN
)
_OLD_RUN = (
    "r.status IN ('completed', 'failed') AND ("
    "(coalesce(r.finished_at, r.started_at) < now() - make_interval(days => %(runs)s) "
    "AND NOT EXISTS (SELECT 1 FROM app.human_reviews h WHERE h.run_id = r.run_id)) "
    "OR r.incident_id IN (SELECT i.incident_id FROM app.incidents i WHERE " + _EXPIRED + "))"
)
# Keeps what an unfinished run needs to continue; a checkpoint whose run is gone goes too.
_OLD_CHECKPOINT = (
    "NOT EXISTS (SELECT 1 FROM app.analysis_runs k WHERE k.run_id::text = c.thread_id AND ("
    "k.status IN ('running', 'awaiting_review') OR coalesce(k.finished_at, k.started_at) "
    ">= now() - make_interval(days => %(checkpoints)s))) "
    "OR c.thread_id IN (SELECT r.run_id::text FROM app.analysis_runs r WHERE " + _OLD_RUN + ")"
)
CHECKPOINT_ROWS = "workflow checkpoint rows"
# In this order: a rule looks at the rows that the later ones delete.
RULES = (
    (
        "imported log lines",
        "FROM app.log_events WHERE import_id IS NOT NULL "
        "AND ts < now() - make_interval(days => %(imported)s)",
    ),
    (
        "pasted logs",  # their lines go with them
        "FROM app.pasted_logs i WHERE pasted_at < now() - make_interval(days => %(imported)s) "
        "AND " + _NO_OPEN_RUN,
    ),
    (
        "imported changes",
        "FROM app.change_events WHERE details ? 'external_id' "
        "AND ts < now() - make_interval(days => %(imported)s)",
    ),
    (
        "saved model answers",
        "FROM app.llm_cache WHERE created_at < now() - make_interval(days => %(cache)s)",
    ),
    (CHECKPOINT_ROWS, "FROM orchestration.checkpoint_writes c WHERE " + _OLD_CHECKPOINT),
    (CHECKPOINT_ROWS, "FROM orchestration.checkpoint_blobs c WHERE " + _OLD_CHECKPOINT),
    (CHECKPOINT_ROWS, "FROM orchestration.checkpoints c WHERE " + _OLD_CHECKPOINT),
    ("finished runs", "FROM app.analysis_runs r WHERE " + _OLD_RUN),
    ("imported tickets", "FROM app.incidents i WHERE " + _EXPIRED),
)


def purge(conn: psycopg.Connection, limits: dict[str, int | None], apply: bool) -> dict[str, int]:
    """How many rows of each kind are past their limit, deleting them if `apply`.

    `limits` holds days under `checkpoints`, `runs`, `cache` and `imported`. Rows that go with a
    run or a ticket (steps, reports, reviews, drafts) are not counted. The caller commits.
    """
    # The API creates the checkpoint tables when it first starts.
    has_checkpoints = conn.execute("SELECT to_regclass('orchestration.checkpoints')").fetchone()[0]
    counts = dict.fromkeys((label for label, _ in RULES), 0)
    for label, rule in RULES:
        if label == CHECKPOINT_ROWS and not has_checkpoints:
            continue
        if apply:
            if rule.startswith("FROM app.analysis_runs"):
                # Or a review saved right now would be deleted with its run.
                conn.execute("LOCK TABLE app.human_reviews IN SHARE MODE")
            counts[label] += conn.execute("DELETE " + rule, limits).rowcount
        else:
            counts[label] += conn.execute("SELECT count(*) " + rule, limits).fetchone()[0]
    return counts


def kept(conn: psycopg.Connection, limits: dict[str, int | None]) -> dict[str, int]:
    """Tickets past the limit for imported data that stay, by reason; empty if there are none."""
    blocked, typed_in = conn.execute(
        "SELECT count(*) FILTER (WHERE external_ref IS NOT NULL AND EXISTS (SELECT 1 "
        "FROM app.analysis_runs a WHERE a.incident_id = i.incident_id "
        "AND a.status IN ('running', 'awaiting_review'))), "
        "count(*) FILTER (WHERE external_ref IS NULL AND NOT EXISTS (SELECT 1 "
        "FROM eval.ground_truth g WHERE g.incident_id = i.incident_id)) "
        "FROM app.incidents i WHERE reported_at < now() - make_interval(days => %(imported)s)",
        limits,
    ).fetchone()
    reasons = {
        "expired imported tickets with a run in progress or waiting for review": blocked,
        "tickets of the same age that were typed in, not imported": typed_in,
    }
    return {reason: count for reason, count in reasons.items() if count}


def imported_from(conn: psycopg.Connection) -> str:
    """The systems this database holds imports from, in words.

    The demo and the real-data copy have the same database name; this tells them apart.
    """
    rows = conn.execute("SELECT DISTINCT source FROM app.imports ORDER BY source").fetchall()
    if not rows:
        return "no imported data"
    return f"imported data: {', '.join(row[0] for row in rows)}"


def _days(text: str) -> int:
    """A limit from the command line, in days."""
    if not text.isdecimal() or not 1 <= int(text) <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"give a number of days from 1 to {MAX_DAYS}")
    return int(text)


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-purge`."""
    parser = argparse.ArgumentParser(
        prog="rca-purge", description="List old data and, with --apply, delete it."
    )
    parser.add_argument("--checkpoint-days", type=_days, default=7, help="default: 7")
    parser.add_argument("--run-days", type=_days, default=90, help="unreviewed runs; default: 90")
    parser.add_argument("--cache-days", type=_days, default=30, help="model answers; default: 30")
    parser.add_argument(
        "--imported-days",
        type=_days,
        help="imported and pasted logs, changes, tickets; no default, so they are kept without it",
    )
    parser.add_argument("--apply", action="store_true", help="delete; there is no undo")
    args = parser.parse_args(argv)
    limits = {
        "checkpoints": args.checkpoint_days,
        "runs": args.run_days,
        "cache": args.cache_days,
        "imported": args.imported_days,
    }
    try:
        settings = get_settings()
        with connect(settings, "owner") as conn:
            conn.read_only = not args.apply
            counts = purge(conn, limits, args.apply)
            stay = kept(conn, limits)
            holds = imported_from(conn)
    except ConfigError as exc:
        sys.exit(f"rca-purge: {exc}")
    except psycopg.Error as exc:
        # Its message can quote a row, so only the kind of error is shown.
        sys.exit(f"rca-purge: database error {type(exc).__name__}; nothing was deleted")
    print(f"rca-purge: database {settings.postgres_db}, {holds}")
    for label, count in counts.items():
        print(f"  {label}: {count} {'deleted' if args.apply else 'would be deleted'}")
    for reason, count in stay.items():
        print(f"  kept: {count} {reason}")
    if args.imported_days is None:
        print("  imported data: not checked; give --imported-days to include it")
    if not args.apply:
        print("Nothing was deleted. Add --apply to delete.")


if __name__ == "__main__":
    main()
