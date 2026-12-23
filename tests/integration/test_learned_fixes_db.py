"""Learned fixes and step verdicts against the Docker database.

A probe incident is marked fixed, a draft is approved and published as the owner, then search
finds the learned document only when learned documents are switched on. The API role can
decide a draft but cannot rewrite its text or touch the knowledge base. Everything the test
writes is removed by the owner afterwards.
"""

from collections.abc import Iterator

import psycopg
import pytest
from pgvector.psycopg import register_vector
from psycopg import errors

from rca.rag.learned import publish_approved
from rca.rag.retriever import RetrievalParams, hybrid_search

pytestmark = pytest.mark.integration
PROBE = "INC-999904"
MARKER = "zebraquartz"  # a word no curated document contains, so full-text finds only the probe


class SameVectorEmbedder:
    """Gives every text the same unit vector, so the probe's chunks rank by full-text match."""

    model_name = "test-same-vector"
    dim = 384

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """One identical vector per text."""
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        """The first axis."""
        return [1.0] + [0.0] * (self.dim - 1)


@pytest.fixture
def owner(connect_as) -> Iterator[psycopg.Connection]:
    """The owner, with a fixed probe incident and an approved draft; all removed afterwards."""
    conn = connect_as("owner")
    conn.execute(
        "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, status) "
        "VALUES (%s, 'learned probe', '2026-11-02T10:41:00Z', 'SEV4', 'used by a test', "
        "'resolved')",
        (PROBE,),
    )
    try:
        yield conn
    finally:
        conn.execute(
            "DELETE FROM kb.documents WHERE doc_id IN "
            "(SELECT published_doc_id FROM app.kb_drafts WHERE incident_id = %s)",
            (PROBE,),
        )
        # Runs do not cascade from incidents; their reviews and verdicts cascade from runs.
        conn.execute("DELETE FROM app.analysis_runs WHERE incident_id = %s", (PROBE,))
        conn.execute("DELETE FROM app.incidents WHERE incident_id = %s", (PROBE,))


def add_draft(conn: psycopg.Connection, status: str = "approved") -> int:
    """Insert a draft for the probe incident; return its ID."""
    return conn.execute(
        "INSERT INTO app.kb_drafts (incident_id, title, symptoms, cause, fix, status, "
        "created_by, decided_by) VALUES (%s, %s, 'checkout 502', 'a dropped key', "
        "'restored the key', %s, 'Ops 1', 'Lead 2') RETURNING draft_id",
        (PROBE, f"{MARKER} probe fix", status),
    ).fetchone()[0]


def test_an_approved_draft_is_published_and_found_only_when_learned_docs_are_on(
    owner, connect_as
) -> None:
    draft_id = add_draft(owner)
    published = publish_approved(owner, SameVectorEmbedder(), b"test-secret")
    doc_id = f"LRN-{draft_id:04d}"
    assert doc_id in published
    row = owner.execute(
        "SELECT d.doc_type, k.status, k.published_doc_id FROM kb.documents d "
        "JOIN app.kb_drafts k ON k.published_doc_id = d.doc_id WHERE d.doc_id = %s",
        (doc_id,),
    ).fetchone()
    assert row == ("learned", "published", doc_id)
    chunks = owner.execute("SELECT content FROM kb.chunks WHERE doc_id = %s", (doc_id,)).fetchall()
    assert chunks and not [text for (text,) in chunks if "Ops 1" in text or "Lead 2" in text]

    reader = connect_as("agent_ro")
    register_vector(reader)
    embedder = SameVectorEmbedder()
    with_learned = hybrid_search(reader, embedder, MARKER, [], RetrievalParams())
    without = hybrid_search(reader, embedder, MARKER, [], RetrievalParams(include_learned=False))
    assert doc_id in {hit.doc_id for hit in with_learned}
    assert not any(hit.doc_id.startswith("LRN-") for hit in without)

    assert publish_approved(owner, embedder, b"test-secret") == []  # already published


def test_a_draft_of_a_reopened_incident_is_not_published(owner) -> None:
    draft_id = add_draft(owner)
    owner.execute("UPDATE app.incidents SET status = 'open' WHERE incident_id = %s", (PROBE,))
    published = publish_approved(owner, SameVectorEmbedder(), b"test-secret")
    assert f"LRN-{draft_id:04d}" not in published
    status = owner.execute(
        "SELECT status FROM app.kb_drafts WHERE draft_id = %s", (draft_id,)
    ).fetchone()[0]
    assert status == "approved"  # published once the incident is fixed again


def test_the_api_role_decides_drafts_but_cannot_rewrite_them_or_the_kb(owner, connect_as) -> None:
    draft_id = add_draft(owner, status="draft")
    app = connect_as("app")
    app.execute(
        "UPDATE app.kb_drafts SET status = 'approved', decided_by = 'Lead 2', decided_at = now() "
        "WHERE draft_id = %s",
        (draft_id,),
    )
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("UPDATE app.kb_drafts SET fix = 'rm -rf' WHERE draft_id = %s", (draft_id,))
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("DELETE FROM app.kb_drafts WHERE draft_id = %s", (draft_id,))
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("DELETE FROM kb.documents WHERE doc_type = 'learned'")


def test_step_verdicts_are_append_only_and_checked(owner, connect_as) -> None:
    run_id = owner.execute(
        "INSERT INTO app.analysis_runs (run_id, incident_id, run_mode, status, model_name) "
        "VALUES (gen_random_uuid(), %s, 'test', 'completed', 'test') RETURNING run_id",
        (PROBE,),
    ).fetchone()[0]
    review_id = owner.execute(
        "INSERT INTO app.human_reviews (run_id, decision, reviewer) "
        "VALUES (%s, 'approved', 'Ops 1') RETURNING review_id",
        (run_id,),
    ).fetchone()[0]
    app = connect_as("app")
    app.execute(
        "INSERT INTO app.review_step_verdicts (review_id, step_order, verdict) "
        "VALUES (%s, 1, 'good')",
        (review_id,),
    )
    with pytest.raises(errors.CheckViolation):
        app.execute(
            "INSERT INTO app.review_step_verdicts (review_id, step_order, verdict) "
            "VALUES (%s, 2, 'maybe')",
            (review_id,),
        )
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("DELETE FROM app.review_step_verdicts WHERE review_id = %s", (review_id,))


def test_an_incident_has_one_open_draft_at_a_time(owner) -> None:
    first = add_draft(owner, status="draft")
    with pytest.raises(errors.UniqueViolation):
        add_draft(owner, status="approved")
    owner.execute("UPDATE app.kb_drafts SET status = 'rejected' WHERE draft_id = %s", (first,))
    add_draft(owner, status="draft")  # a decided draft leaves room for the next
