"""`rca-seed`: load a generated dataset into Postgres (runs as rca_owner).

    uv run rca-seed --data data

Masks every free-text field on the way in (log messages, attrs, ticket text, change details),
then replaces the contents of the app tables and eval.ground_truth. Reseeding resets the
database: earlier runs, reports and reviews are removed with the incidents they belong to.
The knowledge base is embedded locally and ingested idempotently (unchanged documents are skipped).
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from psycopg.types.json import Jsonb

from rca.config import get_settings
from rca.db.pool import connect
from rca.privacy.masking import mask_json, mask_text
from rca.rag.embedder import make_embedder
from rca.rag.ingest import ingest_kb

LOG_COLUMNS = (
    "ts, service_id, host, level, error_code, message, correlation_id, span_id, "
    "http_status, latency_ms, attrs, dataset_tag"
)


def _rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load(data: Path) -> dict[str, int]:
    """Mask and load `data` into the database; return row counts and masking counts."""
    settings = get_settings()
    secret = settings.require("pseudonym_secret").encode()
    raw = data / "raw"
    masked: Counter[str] = Counter()

    with connect(settings, "owner") as conn, conn.cursor() as cur:
        cur.execute(
            "TRUNCATE app.services, app.log_events, app.change_events, app.incidents, "
            "app.llm_cache, eval.ground_truth, eval.results RESTART IDENTITY CASCADE"
        )

        for s in _rows(raw / "services.jsonl"):
            cur.execute(
                "INSERT INTO app.services (service_id, tier, owner_team, depends_on) "
                "VALUES (%s, %s, %s, %s)",
                (s["service_id"], s["tier"], s["owner_team"], s["depends_on"]),
            )

        logs = 0
        with cur.copy(f"COPY app.log_events ({LOG_COLUMNS}) FROM STDIN") as copy:
            with (raw / "logs.jsonl").open(encoding="utf-8") as f:
                for line in f:
                    e = json.loads(line)
                    message, c1 = mask_text(e["message"], secret)
                    attrs, c2 = mask_json(e["attrs"], secret)
                    masked += c1 + c2
                    copy.write_row(
                        (
                            e["ts"],
                            e["service"],
                            e["host"],
                            e["level"],
                            e["error_code"],
                            message,
                            e["correlation_id"],
                            e["span_id"],
                            e["http_status"],
                            e["latency_ms"],
                            json.dumps(attrs),
                            e["dataset_tag"],
                        )
                    )
                    logs += 1

        changes = _rows(raw / "change_events.jsonl")
        for c in changes:
            details, cnt = mask_json(c["details"], secret)
            masked += cnt
            cur.execute(
                "INSERT INTO app.change_events (change_id, ts, service_id, change_type, version, "
                "details) VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    c["change_id"],
                    c["ts"],
                    c["service"],
                    c["change_type"],
                    c["version"],
                    Jsonb(details),
                ),
            )

        incidents = _rows(raw / "incidents.jsonl")
        for i in incidents:
            title, c1 = mask_text(i["title"], secret)
            symptom, c2 = mask_text(i["symptom"], secret)
            masked += c1 + c2
            cur.execute(
                "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
                "affected_services) VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    i["incident_id"],
                    title,
                    i["reported_at"],
                    i["severity"],
                    symptom,
                    i["affected_services"],
                ),
            )

        labels = _rows(data / "eval" / "ground_truth.jsonl")
        for g in labels:
            cur.execute(
                "INSERT INTO eval.ground_truth (incident_id, split, scenario_type, difficulty, "
                "root_cause_category, acceptable_categories, origin_service, key_fix_actions, "
                "relevant_doc_ids, hidden_cause) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    g["incident_id"],
                    g["split"],
                    g["scenario_type"],
                    g["difficulty"],
                    g["root_cause_category"],
                    g["acceptable_categories"],
                    g["origin_service"],
                    g["key_fix_actions"],
                    g["relevant_doc_ids"],
                    g["hidden_cause"],
                ),
            )
        conn.commit()

    with connect(settings, "owner", autocommit=True) as conn:
        conn.execute("ANALYZE app.log_events")
        conn.execute("ANALYZE app.change_events")

    with connect(settings, "owner") as conn:
        kb = ingest_kb(
            conn,
            data / "kb",
            make_embedder(settings),
            secret,
            settings.chunk_max_chars,
            settings.chunk_overlap,
        )

    return {
        "log_events": logs,
        "change_events": len(changes),
        "incidents": len(incidents),
        "ground_truth": len(labels),
        "kb_documents": kb.documents,
        "kb_unchanged": kb.unchanged,
        "kb_chunks_written": kb.chunks_written,
        **{f"masked_{k.lower()}": v for k, v in sorted(masked.items())},
    }


def main(argv: list[str] | None = None) -> None:
    """CLI entry point for rca-seed."""
    parser = argparse.ArgumentParser(prog="rca-seed", description="Load a generated dataset.")
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    counts = load(args.data)
    print("rca-seed loaded: " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
