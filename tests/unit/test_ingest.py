"""When knowledge-base documents are embedded again, with a fake connection (no database)."""

from pathlib import Path

import pytest

from rca.rag import ingest

DOC = """---
doc_id: KI-900
doc_type: known_issue
title: Pool too small
services: [payment-service]
error_codes: [PAY-4012]
category: DB_POOL_EXHAUSTION
---
## Symptoms
Checkout fails.
"""


class Embedder:
    """An embedder known only by its name; write_document is replaced, so it embeds learned text."""

    dim = 2

    def __init__(self, model_name: str = "model-a") -> None:
        """Use `model_name`."""
        self.model_name = model_name

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """One fixed vector per text."""
        return [[1.0, 0.0] for _ in texts]


class Rows(list):
    """A query result."""

    def fetchall(self) -> list:
        """Every row."""
        return list(self)


class Conn:
    """Answers the two reads of ingest_kb and records its updates."""

    def __init__(self) -> None:
        """No documents; one learned chunk embedded with model-a."""
        self.stored: dict[str, str] = {}
        self.learned_model = "model-a"
        self.updates: list[tuple] = []

    def execute(self, query: str, params: tuple = ()) -> Rows:
        """The stored hashes, the learned chunks of another model, or an update."""
        if query.startswith("SELECT doc_id, content_sha256"):
            return Rows(self.stored.items())
        if "FROM kb.chunks" in query:
            return Rows([("LRN-0001#c0", "text")] if params != (self.learned_model,) else [])
        if query.startswith("UPDATE kb.chunks"):
            self.updates.append(params)
        return Rows()

    def commit(self) -> None:
        """Nothing to commit."""


@pytest.fixture
def ingested(tmp_path: Path, monkeypatch):
    """Ingest one document, then return a function that ingests it again with other settings."""
    (tmp_path / "ki-900.md").write_text(DOC, encoding="utf-8")
    conn = Conn()

    def write(conn, doc, embedder, secret, max_chars, overlap) -> int:
        conn.stored[doc.doc_id] = ingest.fingerprint(doc, embedder.model_name, max_chars, overlap)
        return 1

    monkeypatch.setattr(ingest, "write_document", write)

    def run(model: str = "model-a", max_chars: int = 1200, overlap: int = 150):
        stats = ingest.ingest_kb(conn, tmp_path, Embedder(model), b"s", max_chars, overlap)
        return stats, conn

    assert run()[0].chunks_written == 1
    return run


def test_an_unchanged_document_is_skipped(ingested) -> None:
    stats, conn = ingested()
    assert stats.unchanged == 1 and stats.chunks_written == 0 and conn.updates == []


@pytest.mark.parametrize("change", [{"model": "model-b"}, {"max_chars": 600}, {"overlap": 0}])
def test_new_embedding_settings_write_the_document_again(ingested, change: dict) -> None:
    stats, _ = ingested(**change)
    assert stats.unchanged == 0 and stats.chunks_written == 1


def test_a_new_model_embeds_learned_chunks_again(ingested) -> None:
    _, conn = ingested(model="model-b")
    assert conn.updates == [("[1.0000000,0.0000000]", "model-b", "LRN-0001#c0")]
