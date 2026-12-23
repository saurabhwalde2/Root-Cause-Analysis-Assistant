"""Store imported rows. Nothing here commits: the caller owns the transaction."""

import hashlib
import re
from collections.abc import Callable, Iterator
from itertools import chain
from pathlib import Path

import psycopg
import yaml
from psycopg.types.json import Jsonb

from rca.config import Settings
from rca.importing.mapping import Export, Mapping
from rca.importing.rows import (
    Report,
    RowError,
    RowReader,
    change_record,
    incident_record,
    log_record,
    read_rows,
)
from rca.rag.chunking import KbDocument, parse_document
from rca.rag.ingest import fingerprint
from rca.taxonomy import RootCauseCategory, parse_service

MAX_REFUSED = 0.05  # a file with a larger share of refused rows is not loaded at all
KB_DOC_ID = re.compile(r"[A-Z]{2,4}-[\w-]{2,16}")  # what the document tool accepts
FIRST_NUMBER, LAST_NUMBER = 1001, 999_999  # INC- numbers an import may give; six digits at most
DOC_TYPES = ("known_issue", "postmortem", "runbook", "other")


class ImportRefused(RuntimeError):
    """A file was not loaded; `report` says what was wrong with its rows, if any were read."""

    def __init__(self, message: str, report: Report | None = None) -> None:
        """Keep the report so it can still be shown."""
        super().__init__(message)
        self.report = report


def _records[T](
    path: Path, export: Export, reader: RowReader, build: Callable[[RowReader, dict], T]
) -> Iterator[T]:
    """Yield a file's usable records; raise ImportRefused at its end if there were too few."""
    report = reader.report
    for number, row in read_rows(path, export):
        report.read += 1
        try:
            if row is None:
                raise RowError("the row cannot be read")
            record = build(reader, row)
        except RowError as exc:
            report.refuse(number, str(exc))
            continue
        yield record
    refused = report.refused.total()
    if report.read == refused:
        raise ImportRefused(f"{report.kind}: no usable rows; nothing loaded", report)
    if refused > MAX_REFUSED * report.read:
        raise ImportRefused(
            f"{report.kind}: {refused} of {report.read} rows refused, more than "
            f"{MAX_REFUSED:.0%}; nothing loaded",
            report,
        )


def _start(conn: psycopg.Connection, kind: str, source: str, path: Path) -> int:
    """Record the import and return its ID."""
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    return conn.execute(
        "INSERT INTO app.imports (kind, source, file_sha256) VALUES (%s, %s, %s) "
        "RETURNING import_id",
        (kind, source, digest),
    ).fetchone()[0]


def _finish(conn: psycopg.Connection, import_id: int, report: Report) -> Report:
    """Store the import's row counts."""
    conn.execute(
        "UPDATE app.imports SET rows_read = %s, rows_loaded = %s, rows_known = %s, "
        "rows_refused = %s WHERE import_id = %s",
        (report.read, report.loaded, report.known, report.refused.total(), import_id),
    )
    return report


def import_logs(
    conn: psycopg.Connection, path: Path, mapping: Mapping, secret: bytes, dry_run: bool = False
) -> Report:
    """Load log lines, skipping those already stored. A dry run only counts them."""
    report = Report("logs")
    reader = RowReader(mapping.logs, mapping.source, secret, report)
    conn.execute(
        "CREATE TEMP TABLE staged_logs (row_number bigint GENERATED ALWAYS AS IDENTITY, "
        "source_key text, ts timestamptz, service_id text, host text, level text, "
        "error_code text, message text, correlation_id text, span_id text, http_status int, "
        "latency_ms int, attrs jsonb)"
    )
    with (
        conn.cursor() as cursor,
        cursor.copy(
            "COPY staged_logs (source_key, ts, service_id, host, level, error_code, message, "
            "correlation_id, span_id, http_status, latency_ms, attrs) FROM STDIN"
        ) as copy,
    ):
        for record in _records(path, mapping.logs, reader, log_record):
            copy.write_row(record)
    if dry_run:
        report.loaded = conn.execute(
            "SELECT count(DISTINCT source_key) FROM staged_logs s WHERE NOT EXISTS "
            "(SELECT 1 FROM app.log_events l WHERE l.source_key = s.source_key)"
        ).fetchone()[0]
    else:
        import_id = _start(conn, "logs", mapping.source, path)
        report.loaded = conn.execute(
            "INSERT INTO app.log_events (ts, service_id, host, level, error_code, message, "
            "correlation_id, span_id, http_status, latency_ms, attrs, source_key, import_id) "
            "SELECT ts, service_id, host, level, error_code, message, correlation_id, span_id, "
            "http_status, latency_ms, attrs, source_key, %s FROM staged_logs "
            "ORDER BY ts, row_number "
            "ON CONFLICT (source_key) WHERE source_key IS NOT NULL DO NOTHING",
            (import_id,),
        ).rowcount
    report.known = report.read - report.refused.total() - report.loaded
    conn.execute("DROP TABLE staged_logs")
    if dry_run:
        return report
    conn.execute("ANALYZE app.log_events")
    return _finish(conn, import_id, report)


def import_changes(conn: psycopg.Connection, path: Path, mapping: Mapping, secret: bytes) -> Report:
    """Load change events, skipping those already stored.

    A change whose ID another system has used is stored under its `numbered_id`.
    """
    report = Report("changes")
    reader = RowReader(mapping.changes, mapping.source, secret, report)
    import_id = _start(conn, "changes", mapping.source, path)
    for change in _records(path, mapping.changes, reader, change_record):
        taken = conn.execute(
            "SELECT 1 FROM app.change_events WHERE change_id = %s AND details->>'source' <> %s",
            (change["change_id"], mapping.source),
        ).fetchone()
        if taken:
            change["change_id"] = change["numbered_id"]
        added = conn.execute(
            "INSERT INTO app.change_events (change_id, ts, service_id, change_type, version, "
            "details) VALUES (%(change_id)s, %(ts)s, %(service)s, %(type)s, %(version)s, "
            "%(details)s) ON CONFLICT (change_id) DO NOTHING",
            {**change, "details": Jsonb(change["details"])},
        ).rowcount
        report.loaded += added
        report.known += 1 - added
    conn.execute("ANALYZE app.change_events")
    return _finish(conn, import_id, report)


def _free_numbers(conn: psycopg.Connection) -> Iterator[int]:
    """Unused INC- numbers: those after the last imported ticket, then the lower ones.

    Numbers typed by people are only skipped, so a high one cannot use up the range.
    """
    rows = conn.execute(
        "SELECT substr(incident_id, 5)::int, external_ref IS NOT NULL FROM app.incidents"
    ).fetchall()
    taken = {number for number, _ in rows}
    start = max((number + 1 for number, imported in rows if imported), default=FIRST_NUMBER)
    candidates = chain(range(start, LAST_NUMBER + 1), range(FIRST_NUMBER, start))
    return (number for number in candidates if number not in taken)


def import_incidents(
    conn: psycopg.Connection, path: Path, mapping: Mapping, secret: bytes
) -> Report:
    """Load tickets under the next free INC- numbers, skipping those already stored."""
    report = Report("incidents")
    reader = RowReader(mapping.incidents, mapping.source, secret, report)
    import_id = _start(conn, "incidents", mapping.source, path)
    numbers = _free_numbers(conn)
    number = next(numbers, None)
    for ticket in _records(path, mapping.incidents, reader, incident_record):
        if number is None:
            raise ImportRefused(
                "incidents: no free INC- number is left; nothing loaded. Old incidents can be "
                "deleted with rca-purge",
                report,
            )
        added = conn.execute(
            "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
            "affected_services, external_ref) VALUES (%(incident_id)s, %(title)s, "
            "%(reported_at)s, %(severity)s, %(symptom)s, %(services)s, %(external_ref)s) "
            "ON CONFLICT (external_ref) DO NOTHING",
            {**ticket, "incident_id": f"INC-{number}"},
        ).rowcount
        if added:
            number = next(numbers, None)
        report.loaded += added
        report.known += 1 - added
    return _finish(conn, import_id, report)


# --------------------------------------------------------------------------- runbooks
def read_documents(folder: Path) -> list[KbDocument]:
    """Parse and check every Markdown document in `folder`; raise ImportRefused on a problem."""
    documents: dict[str, KbDocument] = {}
    problems = []
    for path in sorted(folder.rglob("*.md")):
        name = path.relative_to(folder).as_posix()
        try:
            document = parse_document(path, folder)
            _check_document(document)
            if document.doc_id in documents:
                other = documents[document.doc_id].source_path
                raise ValueError(f"{document.doc_id} is also the ID of {other}")
            documents[document.doc_id] = document
        except KeyError as exc:
            problems.append(f"{name}: {exc.args[0]} is missing from the header")
        except (yaml.YAMLError, UnicodeDecodeError, TypeError, AttributeError):
            problems.append(f"{name}: the header cannot be read")
        except ValueError as exc:
            problems.append(f"{name}: {str(exc).removeprefix(f'{path}: ')}")
    if problems:
        raise ImportRefused("runbooks: nothing loaded\n  " + "\n  ".join(problems))
    if not documents:
        raise ImportRefused("runbooks: the folder holds no .md files; nothing changed")
    return list(documents.values())


def _check_document(document: KbDocument) -> None:
    """Raise ValueError if a document breaks a limit of the app or names unknown things."""
    if not KB_DOC_ID.fullmatch(document.doc_id):
        raise ValueError("doc_id must look like RB-PAYMENTS-01")
    if document.doc_type not in DOC_TYPES:
        raise ValueError(f"doc_type must be one of {', '.join(DOC_TYPES)}")
    if document.category and document.category not in list(RootCauseCategory):
        raise ValueError("category is not one of the root-cause categories")
    if any(parse_service(name) != name for name in document.services):
        raise ValueError("services names one that is not in the catalog")
    if not document.sections:
        raise ValueError("it has no ## sections")


def documents_plan(
    conn: psycopg.Connection, documents: list[KbDocument], settings: Settings
) -> dict[str, list[str]]:
    """Which documents an ingestion would write, leave alone and remove."""
    stored = dict(
        conn.execute(
            "SELECT doc_id, content_sha256 FROM kb.documents WHERE doc_type <> 'learned'"
        ).fetchall()
    )
    embedding = (settings.embed_model, settings.chunk_max_chars, settings.chunk_overlap)
    unchanged = [
        doc.doc_id for doc in documents if stored.get(doc.doc_id) == fingerprint(doc, *embedding)
    ]
    return {
        "written": [doc.doc_id for doc in documents if doc.doc_id not in unchanged],
        "unchanged": unchanged,
        "removed": sorted(set(stored) - {doc.doc_id for doc in documents}),
    }
