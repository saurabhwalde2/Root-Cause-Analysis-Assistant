"""Retrieval against the real database and embedder (TC-09, TC-10)."""

from pathlib import Path

import pytest

from rca.rag.embedder import make_embedder
from rca.rag.ingest import ingest_kb
from rca.rag.retriever import RetrievalParams, hybrid_search

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def embedder(settings):
    """The real embedder."""
    return make_embedder(settings)


@pytest.fixture
def kb_loaded(connect_as):
    """A read-only connection; skips unless the knowledge base is ingested."""
    conn = connect_as("agent_ro")
    if conn.execute("SELECT count(*) FROM kb.chunks").fetchone()[0] == 0:
        pytest.skip("knowledge base not ingested (run rca-seed)")
    return conn


def test_exact_code_ranks_its_known_issue_first(kb_loaded, embedder) -> None:  # TC-09
    hits = hybrid_search(
        kb_loaded,
        embedder,
        "PAY-4012 payment-service checkout failing",
        ["PAY-4012"],
        RetrievalParams(),
    )
    assert hits[0].doc_id == "KI-007" and hits[0].code_match
    assert len({h.doc_id for h in hits}) >= 3  # at most 2 chunks per document


def test_one_matching_term_is_enough_for_full_text(kb_loaded, embedder) -> None:
    hits = hybrid_search(
        kb_loaded, embedder, "zzzz qqqq KAFKA-1001", ["KAFKA-1001"], RetrievalParams()
    )
    assert hits and hits[0].code_match and "KAFKA-1001" in hits[0].doc_codes


def test_reingest_writes_nothing_new(connect_as, settings, embedder, small_dataset: Path) -> None:
    owner = connect_as("owner", autocommit=False)
    if owner.execute("SELECT count(*) FROM kb.documents").fetchone()[0] == 0:
        pytest.skip("knowledge base not ingested (run rca-seed)")
    before = owner.execute("SELECT array_agg(chunk_id ORDER BY chunk_id) FROM kb.chunks").fetchone()
    stats = ingest_kb(
        owner, small_dataset / "kb", embedder, settings.require("pseudonym_secret").encode()
    )
    after = owner.execute("SELECT array_agg(chunk_id ORDER BY chunk_id) FROM kb.chunks").fetchone()
    assert stats.chunks_written == 0 and stats.unchanged == 52  # TC-10
    assert before == after
