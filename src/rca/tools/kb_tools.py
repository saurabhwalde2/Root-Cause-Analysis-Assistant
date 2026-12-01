"""Read-only knowledge-base tools."""

import re

import psycopg
from pydantic import BaseModel

from rca.rag.embedder import Embedder
from rca.rag.retriever import RetrievalParams, hybrid_search
from rca.schemas.knowledge import KbHit
from rca.schemas.tools import KbDocArgs, SearchKbArgs


class KbDocView(BaseModel):
    """A knowledge-base document rebuilt from its chunks, section by section."""

    doc_id: str
    doc_type: str
    title: str
    category: str | None
    error_codes: list[str]
    sections: dict[str, str]  # heading -> text
    section_chunks: dict[str, str] = {}  # heading -> the chunk that starts that section
    chunk_ids: list[str]


def search_kb(
    args: SearchKbArgs, conn: psycopg.Connection, embedder: Embedder, params: RetrievalParams
) -> list[KbHit]:
    """Hybrid search; returns fused hits with stable chunk IDs."""
    return hybrid_search(conn, embedder, args.query, args.codes, params)


_SECTION = re.compile(r"^([A-Z][A-Za-z ]{2,30}): (.*)$", re.DOTALL)


def get_kb_doc(args: KbDocArgs, conn: psycopg.Connection) -> KbDocView | None:
    """One document with its sections rebuilt from its chunks (None if unknown)."""
    doc = conn.execute(
        "SELECT doc_id, doc_type, title, category, error_codes FROM kb.documents WHERE doc_id = %s",
        (args.doc_id,),
    ).fetchone()
    if doc is None:
        return None
    doc_id, doc_type, title, category, error_codes = doc
    chunks = conn.execute(
        "SELECT chunk_id, content FROM kb.chunks WHERE doc_id = %s ORDER BY chunk_index",
        (args.doc_id,),
    ).fetchall()
    sections: dict[str, str] = {}
    section_chunks: dict[str, str] = {}
    for chunk_id, content in chunks:
        body = content.split("\n", 1)[1] if "\n" in content else content  # drop the header
        section = _SECTION.match(body)
        if section:
            sections.setdefault(section.group(1), section.group(2))
            section_chunks.setdefault(section.group(1), chunk_id)
    return KbDocView(
        doc_id=doc_id,
        doc_type=doc_type,
        title=title,
        category=category,
        error_codes=list(error_codes),
        sections=sections,
        section_chunks=section_chunks,
        chunk_ids=[chunk_id for chunk_id, _ in chunks],
    )
