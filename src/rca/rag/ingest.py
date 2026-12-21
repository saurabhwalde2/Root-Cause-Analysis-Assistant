"""Load knowledge-base Markdown into kb.documents / kb.chunks. Idempotent by content hash.

Runs as rca_owner (from rca-seed). A document is skipped if its text, the embedding model and
the chunk settings are unchanged; otherwise its chunks are replaced. Documents no longer on disk
are removed, except learned ones: those come from approved drafts (rag/learned.py), not from files.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import psycopg

from rca.privacy.masking import mask_text
from rca.rag.chunking import KbDocument, chunk_document, parse_document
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
    existing = dict(
        conn.execute(
            "SELECT doc_id, content_sha256 FROM kb.documents WHERE doc_type <> 'learned'"
        ).fetchall()
    )
    seen: set[str] = set()
    for path in paths:
        doc = parse_document(path, kb_dir)
        seen.add(doc.doc_id)
        stats.documents += 1
        if existing.get(doc.doc_id) == fingerprint(doc, embedder.model_name, max_chars, overlap):
            stats.unchanged += 1
            continue
        stats.chunks_written += write_document(conn, doc, embedder, secret, max_chars, overlap)
    for doc_id in sorted(set(existing) - seen):
        conn.execute("DELETE FROM kb.documents WHERE doc_id = %s", (doc_id,))
        stats.removed += 1
    _embed_learned_again(conn, embedder)
    conn.commit()
    return stats


def fingerprint(doc: KbDocument, model_name: str, max_chars: int, overlap: int) -> str:
    """A hash of everything a document's stored chunks depend on: its text and the settings."""
    parts = (doc.sha256, model_name, str(max_chars), str(overlap))
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def _embed_learned_again(conn: psycopg.Connection, embedder: Embedder) -> None:
    """Replace the vectors of learned chunks made by another model; they have no file to reload."""
    rows = conn.execute(
        "SELECT chunk_id, content FROM kb.chunks JOIN kb.documents USING (doc_id) "
        "WHERE doc_type = 'learned' AND embed_model <> %s ORDER BY chunk_id",
        (embedder.model_name,),
    ).fetchall()
    vectors = embedder.embed_documents([content for _, content in rows]) if rows else []
    for (chunk_id, _), vector in zip(rows, vectors, strict=True):
        conn.execute(
            "UPDATE kb.chunks SET embedding = %s::vector, embed_model = %s WHERE chunk_id = %s",
            (to_vector_literal(vector), embedder.model_name, chunk_id),
        )


def write_document(
    conn: psycopg.Connection,
    doc: KbDocument,
    embedder: Embedder,
    secret: bytes,
    max_chars: int = 1200,
    overlap: int = 150,
) -> int:
    """Replace `doc` and its chunks (masked, embedded) in the knowledge base; return the chunks.

    Does not commit: the caller decides when the change lands.
    """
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
            mask_text(doc.title, secret)[0],
            list(doc.services),
            list(doc.error_codes),
            doc.category,
            doc.source_path,
            fingerprint(doc, embedder.model_name, max_chars, overlap),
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
    return len(chunks)
