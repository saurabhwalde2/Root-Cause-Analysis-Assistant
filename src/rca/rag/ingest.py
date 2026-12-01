"""Load knowledge-base Markdown into kb.documents / kb.chunks. Idempotent by content hash.

Runs as rca_owner (from rca-seed). A document whose sha256 is unchanged is skipped; a changed
document has its chunks replaced. Documents no longer on disk are removed.
"""

from dataclasses import dataclass
from pathlib import Path

import psycopg

from rca.privacy.masking import mask_text
from rca.rag.chunking import chunk_document, parse_document
from rca.rag.embedder import Embedder, to_vector_literal


@dataclass
class IngestStats:
    """What one ingestion did: documents seen, skipped, chunks written, removed."""

    documents: int = 0
    unchanged: int = 0
    chunks_written: int = 0
    removed: int = 0


def ingest_kb(
    conn: psycopg.Connection,
    kb_dir: Path,
    embedder: Embedder,
    secret: bytes,
    max_chars: int = 1200,
    overlap: int = 150,
) -> IngestStats:
    """Ingest every `*.md` under `kb_dir`; commit and return what changed."""
    stats = IngestStats()
    paths = sorted(kb_dir.rglob("*.md"))
    existing = dict(conn.execute("SELECT doc_id, content_sha256 FROM kb.documents").fetchall())
    seen: set[str] = set()
    for path in paths:
        doc = parse_document(path, kb_dir)
        seen.add(doc.doc_id)
        stats.documents += 1
        if existing.get(doc.doc_id) == doc.sha256:
            stats.unchanged += 1
            continue
        chunks = chunk_document(doc, max_chars, overlap)
        contents = [mask_text(chunk.content, secret)[0] for chunk in chunks]
        vectors = embedder.embed_documents(contents)
        conn.execute("DELETE FROM kb.documents WHERE doc_id = %s", (doc.doc_id,))
        conn.execute(
            "INSERT INTO kb.documents (doc_id, doc_type, title, service_ids, error_codes, "
            "category, source_path, content_sha256) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                doc.doc_id,
                doc.doc_type,
                doc.title,
                list(doc.services),
                list(doc.error_codes),
                doc.category,
                doc.source_path,
                doc.sha256,
            ),
        )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO kb.chunks (chunk_id, doc_id, chunk_index, content, embedding, "
                "embed_model) VALUES (%s, %s, %s, %s, %s::vector, %s)",
                [
                    (
                        chunk.chunk_id,
                        chunk.doc_id,
                        chunk.index,
                        text,
                        to_vector_literal(vector),
                        embedder.model_name,
                    )
                    for chunk, text, vector in zip(chunks, contents, vectors, strict=True)
                ],
            )
        stats.chunks_written += len(chunks)
    for doc_id in sorted(set(existing) - seen):
        conn.execute("DELETE FROM kb.documents WHERE doc_id = %s", (doc_id,))
        stats.removed += 1
    conn.commit()
    return stats
