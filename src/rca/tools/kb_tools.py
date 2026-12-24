"""Read-only knowledge-base tools."""

import re
from os.path import commonprefix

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


def search_kb(
    args: SearchKbArgs, conn: psycopg.Connection, embedder: Embedder, params: RetrievalParams
) -> list[KbHit]:
    """Hybrid search; returns fused hits with stable chunk IDs."""
    return hybrid_search(conn, embedder, args.query, args.codes, params)


_SECTION = re.compile(r"^([A-Z][A-Za-z ]{2,30}): (.*)$", re.DOTALL)
# shortcut: a long section is joined again only if its pieces share this many characters, so
# CHUNK_OVERLAP must stay well above it (it is 150); store the heading per chunk to lift that.
_SHARED_CHARS = 20


def _continuation(text: str, piece: str) -> str | None:
    """What `piece` adds to `text` if it is the next window of that section, else None.

    A window repeats the end of the one before it. The repeated part can start inside a masked
    value and then differ there, so it is found by its end. Of several places where that end
    occurs, the right one has the longest match before it.
    """
    shared = re.escape(text[-_SHARED_CHARS:])
    ends = [match.end() for match in re.finditer(shared, piece)]
    if len(text) < _SHARED_CHARS or not ends:
        return None
    length, end = max((len(commonprefix([text[::-1], piece[:e][::-1]])), e) for e in ends)
    if length < end and _SECTION.match(piece):  # a new section that repeats the sentence
        return None
    return piece[end:]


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
    heading = ""
    for chunk_id, content in chunks:
        body = content.split("\n", 1)[1] if "\n" in content else content  # drop the header
        more = _continuation(sections.get(heading, ""), body)
        if more is not None:
            sections[heading] += more
        elif section := _SECTION.match(body):
            heading = section.group(1)
            sections.setdefault(heading, section.group(2))
            section_chunks.setdefault(heading, chunk_id)
    return KbDocView(
        doc_id=doc_id,
        doc_type=doc_type,
        title=title,
        category=category,
        error_codes=list(error_codes),
        sections=sections,
        section_chunks=section_chunks,
    )
