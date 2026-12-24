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


def _require_doc(conn, doc_id: str) -> None:
    """Skip when the seeded dataset is the other simulated system (shop or internal IT)."""
    if conn.execute("SELECT 1 FROM kb.documents WHERE doc_id = %s", (doc_id,)).fetchone() is None:
        pytest.skip(f"{doc_id} is not in the seeded knowledge base")


@pytest.mark.parametrize(
    ("query", "code", "doc_id"),
    [
        ("PAY-4012 payment-service checkout failing", "PAY-4012", "KI-007"),
        ("DHCP-5001 dhcp-server Wi-Fi clients get no address", "DHCP-5001", "KI-101"),
    ],
)
def test_exact_code_ranks_its_known_issue_first(
    kb_loaded, embedder, query: str, code: str, doc_id: str
) -> None:  # TC-09
    _require_doc(kb_loaded, doc_id)
    hits = hybrid_search(kb_loaded, embedder, query, [code], RetrievalParams())
    assert hits[0].doc_id == doc_id and hits[0].code_match
    assert len({h.doc_id for h in hits}) >= 3  # at most 2 chunks per document


@pytest.mark.parametrize(
    ("code", "doc_id"), [("KAFKA-1001", "RB-KAFKA-01"), ("FS-1001", "RB-FS-01")]
)
def test_one_matching_term_is_enough_for_full_text(
    kb_loaded, embedder, code: str, doc_id: str
) -> None:
    _require_doc(kb_loaded, doc_id)
    hits = hybrid_search(kb_loaded, embedder, f"zzzz qqqq {code}", [code], RetrievalParams())
    assert hits and hits[0].code_match and code in hits[0].doc_codes


def test_a_cause_described_in_words_gets_a_slot_next_to_code_matches(kb_loaded, embedder) -> None:
    # FW-5040 and PROXY-5020 boost the provider documents into every slot; KI-120 lists no code.
    _require_doc(kb_loaded, "KI-120")
    query = (
        "FW-5040 PROXY-5020 isp-uplink Inspection engine CPU at 97% with 1252 sessions queued "
        "for TLS inspection after config; config tls_inspection: off -> on Cloud apps timing out"
    )
    hits = hybrid_search(kb_loaded, embedder, query, ["FW-5040", "PROXY-5020"], RetrievalParams())
    assert hits[0].code_match
    assert hits[-1].doc_id == "KI-120" and not hits[-1].code_match


def test_reingest_writes_nothing_new(connect_as, settings, embedder, small_dataset: Path) -> None:
    owner = connect_as("owner", autocommit=False)
    live = {
        row[0]
        for row in owner.execute("SELECT doc_id FROM kb.documents WHERE doc_type <> 'learned'")
    }
    ours = {path.stem for path in (small_dataset / "kb").rglob("*.md")}
    # ingest_kb commits and removes documents it was not given: only run it on the same KB.
    if live != ours:
        pytest.skip("the seeded knowledge base is another dataset (or not ingested)")
    before = owner.execute("SELECT array_agg(chunk_id ORDER BY chunk_id) FROM kb.chunks").fetchone()
    stats = ingest_kb(
        owner, small_dataset / "kb", embedder, settings.require("pseudonym_secret").encode()
    )
    after = owner.execute("SELECT array_agg(chunk_id ORDER BY chunk_id) FROM kb.chunks").fetchone()
    assert stats.chunks_written == 0 and stats.unchanged == len(ours)  # TC-10
    assert before == after
