"""`rca-import`: load exported logs, changes, incidents and runbooks (runs as rca_owner).

    rca-import --mapping config/my_mapping.toml --logs imports/logs.csv --dry-run

Files are checked, masked and added to what is stored; nothing already stored is changed. The
logs, changes and incidents of one command load together or not at all. Runbooks come last and
replace the set of documents, so --kb needs the full folder. A dry run stores nothing.
"""

import argparse
import sys
from pathlib import Path

import psycopg

from rca.config import ConfigError, get_settings
from rca.db.catalog import check_catalog, save_catalog
from rca.db.pool import connect
from rca.importing.load import (
    ImportRefused,
    documents_plan,
    import_changes,
    import_incidents,
    import_logs,
    read_documents,
)
from rca.importing.mapping import MappingError, load_mapping
from rca.importing.rows import Report
from rca.rag.embedder import make_embedder
from rca.rag.ingest import ingest_kb
from rca.taxonomy import CatalogError

IMPORT_LOCK = 72_401  # one import at a time, or two could hand out the same INC- number
NAMES_SHOWN = 20


def run(args: argparse.Namespace) -> None:
    """Import the files named in `args` and print a report; raises if one is refused."""
    mapping = load_mapping(args.mapping) if args.mapping else None
    for kind in ("logs", "changes", "incidents"):
        if getattr(args, kind) and (mapping is None or getattr(mapping, kind) is None):
            raise MappingError(f"--{kind} needs a mapping file with a [{kind}] section")
    documents = read_documents(args.kb) if args.kb else None
    settings = get_settings()
    secret = settings.require("pseudonym_secret").encode()

    with connect(settings, "owner") as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (IMPORT_LOCK,))
        check_catalog(conn)
        save_catalog(conn)
        if args.changes:
            print(describe(import_changes(conn, args.changes, mapping, secret), args.dry_run))
        if args.logs:
            report = import_logs(conn, args.logs, mapping, secret, args.dry_run)
            print(describe(report, args.dry_run))
        if args.incidents:
            print(describe(import_incidents(conn, args.incidents, mapping, secret), args.dry_run))
        if args.dry_run:
            conn.rollback()
        else:
            conn.commit()
        if documents is not None:
            print(_describe_documents(documents_plan(conn, documents, settings), args.dry_run))
            if not args.dry_run:
                ingest_kb(
                    conn,
                    args.kb,
                    make_embedder(settings),
                    secret,
                    settings.chunk_max_chars,
                    settings.chunk_overlap,
                )
    print("Dry run: nothing was stored." if args.dry_run else "Import finished.")


def describe(report: Report, dry_run: bool) -> str:
    """The report as text: counts, reasons and masked service names, never a row."""
    new = "would be new" if dry_run else "new"
    lines = [
        f"{report.kind}: {report.read} rows read, {report.loaded} {new}, "
        f"{report.known} already stored, {report.refused.total()} refused"
    ]
    lines += [f"  refused: {reason} ({count})" for reason, count in report.refused.most_common()]
    if report.refused_rows:
        lines.append("  first refused rows: " + ", ".join(map(str, report.refused_rows)))
    if report.unknown_services:
        names = report.unknown_services.most_common(NAMES_SHOWN)
        lines.append("  unknown services: " + ", ".join(f"{name} ({n})" for name, n in names))
    lines += [f"  note: {note} ({count})" for note, count in report.notes.most_common()]
    lines += _describe_quality(report)
    masked = ", ".join(f"{label} {count}" for label, count in sorted(report.masked.items()))
    lines.append(f"  masked: {masked or 'nothing'}")
    return "\n".join(lines)


def _describe_quality(report: Report) -> list[str]:
    """How much of a log file the analysis can use; nothing for other files."""
    if report.first is None or report.last is None:
        return []
    usable = report.usable
    hours = (report.last - report.first).total_seconds() / 3600
    errors = f"  error lines: {usable['errors']}"
    if usable["errors"]:
        errors += (
            f"; {usable['traced'] / usable['errors']:.0%} have a trace ID, "
            f"{usable['coded'] / usable['errors']:.0%} an error code"
        )
    return [
        f"  time range: {report.first:%Y-%m-%d %H:%M} to {report.last:%Y-%m-%d %H:%M} UTC "
        f"({hours:.1f} h)",
        errors,
        f"  response time: on {usable['latency'] / usable['lines']:.0%} of all lines",
    ]


def _describe_documents(plan: dict[str, list[str]], dry_run: bool) -> str:
    """What happens to the runbooks; removals are listed by ID."""
    would = "would be " if dry_run else ""
    text = f"runbooks: {len(plan['written'])} {would}written, {len(plan['unchanged'])} unchanged"
    if plan["removed"]:
        text += f", {len(plan['removed'])} {would}removed: {', '.join(plan['removed'])}"
    return text


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-import`."""
    parser = argparse.ArgumentParser(prog="rca-import", description="Load exported files.")
    parser.add_argument("--mapping", type=Path, help="how the export's columns are named (TOML)")
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--changes", type=Path)
    parser.add_argument("--incidents", type=Path)
    parser.add_argument("--kb", type=Path, help="folder with every runbook (Markdown)")
    parser.add_argument("--dry-run", action="store_true", help="check the files, store nothing")
    args = parser.parse_args(argv)
    if not any((args.logs, args.changes, args.incidents, args.kb)):
        parser.error("name at least one of --logs, --changes, --incidents, --kb")
    try:
        run(args)
    except ImportRefused as exc:
        if exc.report:
            print(describe(exc.report, dry_run=True))
        sys.exit(f"rca-import: {exc}")
    except (MappingError, CatalogError, ConfigError) as exc:
        sys.exit(f"rca-import: {exc}")
    except psycopg.Error as exc:
        # Its message can quote a row, so only the kind of error is shown.
        hint = " (run rca-migrate first)" if isinstance(exc, psycopg.errors.UndefinedTable) else ""
        sys.exit(f"rca-import: database error {type(exc).__name__}{hint}")
    except OSError as exc:
        sys.exit(f"rca-import: cannot read {exc.filename}: {exc.strerror}")


if __name__ == "__main__":
    main()
