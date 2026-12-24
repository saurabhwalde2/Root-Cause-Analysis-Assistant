"""Hybrid retrieval: pgvector cosine + Postgres full-text, fused with Reciprocal Rank Fusion.

Full-text terms are OR-joined, so a chunk needs only one matching term to be a candidate (the
default AND semantics would require every term). Chunks whose document lists one of the query's
error codes get a fixed boost, because embeddings blur exact codes such as PAY-4012. Known
issues get a small extra bonus so that, among documents sharing a code, the curated answer
ranks above historical postmortems.

The boost outweighs any text rank, so when code matches fill every slot, one goes to the best
document that matches on text alone: a cause described in words (a certificate that
expired, a firewall setting) would otherwise never be seen next to the documents for its
symptoms' codes.

Withdrawn documents are left out. Without learned documents (evaluation) they are not: only
learned ones are ever withdrawn as wrong, and a curated one is hidden because a learned one
replaced it.
"""

import re
from dataclasses import dataclass

import psycopg

from rca.rag.embedder import Embedder, to_vector_literal
from rca.schemas.knowledge import KbHit

_SQL = """
WITH v AS (
  SELECT chunk_id, row_number() OVER (ORDER BY embedding <=> %(qvec)s::vector) AS r
  FROM kb.chunks WHERE (%(learned)s OR chunk_id NOT LIKE 'LRN-%%')
    AND (NOT %(learned)s OR doc_id NOT IN (SELECT doc_id FROM app.kb_withdrawals))
  ORDER BY embedding <=> %(qvec)s::vector LIMIT %(cand)s),
f AS (
  SELECT chunk_id, row_number() OVER (ORDER BY ts_rank_cd(tsv, q) DESC) AS r
  FROM kb.chunks, websearch_to_tsquery('english', %(qtext)s) AS q
  WHERE tsv @@ q AND (%(learned)s OR chunk_id NOT LIKE 'LRN-%%')
    AND (NOT %(learned)s OR doc_id NOT IN (SELECT doc_id FROM app.kb_withdrawals))
  ORDER BY ts_rank_cd(tsv, q) DESC LIMIT %(cand)s)
SELECT c.chunk_id, c.doc_id, d.doc_type, d.title, d.category, c.content,
       1 - (c.embedding <=> %(qvec)s::vector) AS cosine,
       COALESCE(1.0 / (%(k)s + v.r), 0) + COALESCE(1.0 / (%(k)s + f.r), 0)
         + CASE WHEN d.error_codes && %(codes)s::text[] THEN %(boost)s ELSE 0 END
         + CASE WHEN d.doc_type = 'known_issue' THEN %(ki_bonus)s ELSE 0 END AS rrf,
       d.error_codes && %(codes)s::text[] AS code_match, d.error_codes
FROM kb.chunks c
JOIN kb.documents d USING (doc_id)
LEFT JOIN v USING (chunk_id)
LEFT JOIN f USING (chunk_id)
WHERE v.chunk_id IS NOT NULL OR f.chunk_id IS NOT NULL
ORDER BY rrf DESC, c.chunk_id
"""

_TERM = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")


@dataclass(frozen=True)
class RetrievalParams:
    """The knobs of hybrid search (set from config in production)."""

    candidates: int = 20
    top_k: int = 5
    max_per_doc: int = 2
    rrf_k: int = 60
    code_boost: float = 0.02
    known_issue_bonus: float = 0.005  # curated answers outrank postmortems that share a code
    ef_search: int = 100
    include_learned: bool = True  # documents learned from approved fixes (IDs start LRN-)


def or_query(text: str, codes: list[str]) -> str:
    """Return a websearch query that matches any one of the codes or terms."""
    terms: list[str] = []
    seen: set[str] = set()
    for term in [*codes, *_TERM.findall(text)]:
        if term.lower() not in seen:
            seen.add(term.lower())
            terms.append(term)
    return " or ".join(terms[:24])


def hybrid_search(
    conn: psycopg.Connection,
    embedder: Embedder,
    query: str,
    codes: list[str],
    params: RetrievalParams,
) -> list[KbHit]:
    """Return up to `top_k` fused hits, at most `max_per_doc` chunks per document.

    If every hit matches a code, the best text-only hit, if any, takes the place of the last
    chunk whose document is listed already, or else of the last hit.
    """
    query_vector = to_vector_literal(embedder.embed_query(query))
    with conn.transaction():
        conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(params.ef_search),))
        rows = conn.execute(
            _SQL,
            {
                "qvec": query_vector,
                "qtext": or_query(query, codes) or "none",
                "codes": codes,
                "cand": params.candidates,
                "k": params.rrf_k,
                "boost": params.code_boost,
                "ki_bonus": params.known_issue_bonus,
                "learned": params.include_learned,
            },
        ).fetchall()
    hits: list[KbHit] = []
    per_doc: dict[str, int] = {}
    for row in rows:
        doc_id = row[1]
        if per_doc.get(doc_id, 0) >= params.max_per_doc:
            continue
        per_doc[doc_id] = per_doc.get(doc_id, 0) + 1
        hits.append(_hit(row))
        if len(hits) == params.top_k:
            break
    if len(hits) == params.top_k and all(hit.code_match for hit in hits):
        text_only = next((row for row in rows if not row[8]), None)
        if text_only is not None:
            doc_ids = [hit.doc_id for hit in hits]
            repeats = [i for i, doc_id in enumerate(doc_ids) if doc_id in doc_ids[:i]]
            hits.pop(repeats[-1] if repeats else -1)
            hits.append(_hit(text_only))
    return hits


def _hit(row: tuple) -> KbHit:
    """A KbHit from one row of the fused search."""
    chunk_id, doc_id, doc_type, title, category, content, cosine, rrf, match, doc_codes = row
    return KbHit(
        chunk_id=chunk_id,
        doc_id=doc_id,
        doc_type=doc_type,
        title=title,
        category=category,
        content=content,
        cosine=round(float(cosine), 4),
        rrf=round(float(rrf), 5),
        code_match=bool(match),
        doc_codes=list(doc_codes),
    )
