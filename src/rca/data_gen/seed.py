"""`rca-seed`: load a generated dataset into Postgres (runs as rca_owner).

    uv run rca-seed --data data

Changes, incidents and labels are validated against their contracts (schemas/records.py) as
they load. The ~150k log lines are checked against `LogEvent` by the test suite instead, because
validating each one here would noticeably slow loading. Every free-text field (log messages,
attrs, ticket text, change details) is masked on the way in. Seeding replaces the contents of
the app tables and eval.ground_truth, so earlier runs, reports and reviews go with their
incidents. Today's count of model requests stays, or the daily quota stop would start over.
The knowledge base is embedded locally and ingested idempotently.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from rca.config import Settings, get_settings
from rca.db.pool import connect
from rca.privacy.masking import mask_json, mask_text
from rca.rag.embedder import make_embedder
from rca.rag.ingest import ingest_kb
from rca.rag.learned import DOC_PREFIX
from rca.schemas.records import ChangeEvent, GroundTruth, Incident
from rca.taxonomy import CatalogError

# The seed deletes every run, so their LangGraph checkpoints go too, or they would pile up
# with each re-seed. The checkpointer creates these tables when the API first starts, so they
# may not exist yet. checkpoint_migrations stays: it records the tables' schema version.
CLEAR_CHECKPOINTS = """
DO $$
BEGIN
  IF to_regclass('orchestration.checkpoints') IS NOT NULL THEN
    TRUNCATE orchestration.checkpoints, orchestration.checkpoint_blobs,
             orchestration.checkpoint_writes;
  END IF;
END $$
"""

# Published fixes outlive a re-seed, and a document's ID is its draft's number. Starting at 1
# again would let the next published fix replace an old one, or be hidden as a withdrawn one.
NUMBER_DRAFTS_AFTER_PUBLISHED = """
SELECT setval(pg_get_serial_sequence('app.kb_drafts', 'draft_id'),
              max(substr(doc_id, length(%(prefix)s) + 1)::bigint))
FROM (SELECT doc_id FROM kb.documents UNION SELECT doc_id FROM app.kb_withdrawals) AS used
WHERE doc_id ~ ('^' || %(prefix)s || '[0-9]+$')
HAVING count(*) > 0
"""

COPY_LOGS = (
    "COPY app.log_events (ts, service_id, host, level, error_code, message, correlation_id, "
    "span_id, http_status, latency_ms, attrs, dataset_tag) FROM STDIN"
)


def load(data_dir: Path) -> dict[str, int]:
    """Validate, mask and load `data_dir`; return row counts and how much PII was masked."""
    settings = get_settings()
    secret = settings.require("pseudonym_secret").encode()
    raw_dir = data_dir / "raw"
    masked: Counter[str] = Counter()

    with connect(settings, "owner") as conn:
        clear_tables(conn)
        _load_services(conn, raw_dir / "services.jsonl")
        log_count = _load_logs(conn, raw_dir / "logs.jsonl", secret, masked)
        changes = _load_changes(conn, raw_dir / "change_events.jsonl", secret, masked)
        incidents = _load_incidents(conn, raw_dir / "incidents.jsonl", secret, masked)
        labels = _load_ground_truth(conn, data_dir / "eval" / "ground_truth.jsonl")
        conn.commit()

    with connect(settings, "owner", autocommit=True) as conn:
        conn.execute("ANALYZE app.log_events")
        conn.execute("ANALYZE app.change_events")

    kb_stats = _ingest_knowledge_base(settings, data_dir / "kb", secret)
    return {
        "log_events": log_count,
        "change_events": changes,
        "incidents": incidents,
        "ground_truth": labels,
        "kb_documents": kb_stats.documents,
        "kb_unchanged": kb_stats.unchanged,
        "kb_chunks_written": kb_stats.chunks_written,
        **{f"masked_{label.lower()}": count for label, count in sorted(masked.items())},
    }


def clear_tables(conn: psycopg.Connection) -> None:
    """Empty every table the dataset or its runs fill, keeping today's model requests.

    The kept rows lose their run, which no longer exists; only the daily quota reads them.
    Raises CatalogError, changing nothing, if rca-import has loaded data here.
    """
    has_imports = conn.execute("SELECT to_regclass('app.imports')").fetchone()[0]
    if has_imports and conn.execute("SELECT 1 FROM app.imports LIMIT 1").fetchone():
        raise CatalogError(
            "this database holds imported data, and loading the demo would delete it; "
            "use a separate database for the demo"
        )
    conn.execute("LOCK TABLE app.llm_calls IN ACCESS EXCLUSIVE MODE")
    kept = conn.execute(
        "SELECT task, model, created_at, usage_date_pt FROM app.llm_calls WHERE NOT cached "
        "AND usage_date_pt = (now() AT TIME ZONE 'America/Los_Angeles')::date"
    ).fetchall()
    conn.execute(
        "TRUNCATE app.services, app.log_events, app.change_events, app.incidents, "
        "app.llm_cache, eval.ground_truth, eval.results RESTART IDENTITY CASCADE"
    )
    conn.execute(CLEAR_CHECKPOINTS)
    conn.execute(NUMBER_DRAFTS_AFTER_PUBLISHED, {"prefix": DOC_PREFIX})
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO app.llm_calls (task, model, created_at, usage_date_pt) "
            "VALUES (%s, %s, %s, %s)",
            kept,
        )


def _lines(path: Path) -> Iterator[str]:
    """Non-empty lines of a JSONL file."""
    with path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                yield line


def _records[RecordT: BaseModel](path: Path, model: type[RecordT]) -> Iterator[RecordT]:
    """Read a JSONL file, validating each record against `model`."""
    for line in _lines(path):
        yield model.model_validate_json(line)


def _load_services(conn: psycopg.Connection, path: Path) -> None:
    """Insert the service catalogue."""
    for line in _lines(path):
        service = json.loads(line)
        conn.execute(
            "INSERT INTO app.services (service_id, tier, owner_team, depends_on) "
            "VALUES (%s, %s, %s, %s)",
            (service["service_id"], service["tier"], service["owner_team"], service["depends_on"]),
        )


def _load_logs(conn: psycopg.Connection, path: Path, secret: bytes, masked: Counter[str]) -> int:
    """Bulk-load log events with COPY, masking message and attrs first."""
    count = 0
    with (
        conn.cursor() as cursor,
        cursor.copy(COPY_LOGS) as copy,
    ):
        for line in _lines(path):
            event = json.loads(line)
            message, message_counts = mask_text(event["message"], secret)
            attrs, attr_counts = mask_json(event["attrs"], secret)
            masked.update(message_counts + attr_counts)
            copy.write_row(
                (
                    event["ts"],
                    event["service"],
                    event["host"],
                    event["level"],
                    event["error_code"],
                    message,
                    event["correlation_id"],
                    event["span_id"],
                    event["http_status"],
                    event["latency_ms"],
                    json.dumps(attrs),
                    event["dataset_tag"],
                )
            )
            count += 1
    return count


def _load_changes(conn: psycopg.Connection, path: Path, secret: bytes, masked: Counter[str]) -> int:
    """Insert change events with masked details; return how many."""
    count = 0
    for change in _records(path, ChangeEvent):
        details, detail_counts = mask_json(change.details, secret)
        masked.update(detail_counts)
        conn.execute(
            "INSERT INTO app.change_events (change_id, ts, service_id, change_type, version, "
            "details) VALUES (%s, %s, %s, %s, %s, %s)",
            (
                change.change_id,
                change.ts,
                change.service.value,
                change.change_type,
                change.version,
                Jsonb(details),
            ),
        )
        count += 1
    return count


def _load_incidents(
    conn: psycopg.Connection, path: Path, secret: bytes, masked: Counter[str]
) -> int:
    """Insert tickets with masked title and symptom; return how many."""
    count = 0
    for incident in _records(path, Incident):
        title, title_counts = mask_text(incident.title, secret)
        symptom, symptom_counts = mask_text(incident.symptom, secret)
        masked.update(title_counts + symptom_counts)
        conn.execute(
            "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
            "affected_services) VALUES (%s, %s, %s, %s, %s, %s)",
            (
                incident.incident_id,
                title,
                incident.reported_at,
                incident.severity.value,
                symptom,
                [service.value for service in incident.affected_services],
            ),
        )
        count += 1
    return count


def _load_ground_truth(conn: psycopg.Connection, path: Path) -> int:
    """Insert the labels into eval.ground_truth; return how many."""
    count = 0
    for label in _records(path, GroundTruth):
        conn.execute(
            "INSERT INTO eval.ground_truth (incident_id, split, scenario_type, difficulty, "
            "root_cause_category, acceptable_categories, origin_service, key_fix_actions, "
            "relevant_doc_ids, hidden_cause) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                label.incident_id,
                label.split,
                label.scenario_type,
                label.difficulty.value,
                label.root_cause_category.value,
                [category.value for category in label.acceptable_categories],
                label.origin_service.value if label.origin_service else None,
                label.key_fix_actions,
                label.relevant_doc_ids,
                label.hidden_cause,
            ),
        )
        count += 1
    return count


def _ingest_knowledge_base(settings: Settings, kb_dir: Path, secret: bytes):
    """Chunk, embed and load the KB Markdown as rca_owner."""
    with connect(settings, "owner") as conn:
        return ingest_kb(
            conn,
            kb_dir,
            make_embedder(settings),
            secret,
            settings.chunk_max_chars,
            settings.chunk_overlap,
        )


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-seed`."""
    parser = argparse.ArgumentParser(prog="rca-seed", description="Load a generated dataset.")
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    try:
        counts = load(args.data)
    except CatalogError as exc:
        sys.exit(f"rca-seed: {exc}")
    print("rca-seed loaded: " + ", ".join(f"{name}={value}" for name, value in counts.items()))


if __name__ == "__main__":
    main()
