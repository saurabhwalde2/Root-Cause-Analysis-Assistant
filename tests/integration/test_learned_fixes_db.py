"""Learned fixes and step verdicts against the Docker database.

A probe incident is marked fixed, a draft is approved and published as the owner, then search
finds the learned document only when learned documents are switched on. The API role can
decide a draft but cannot rewrite its text or touch the knowledge base. Everything the test
writes is removed by the owner afterwards.
"""

from collections.abc import Iterator
from contextlib import nullcontext

import psycopg
import pytest
from pgvector.psycopg import register_vector
from psycopg import errors

from rca.db.repositories import Repository
from rca.rag.learned import publish_approved, withdraw
from rca.rag.retriever import RetrievalParams, hybrid_search
from rca.schemas.tools import KbDocArgs
from rca.tools.kb_tools import get_kb_doc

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


def test_a_withdrawn_fix_is_never_found_again(owner, connect_as) -> None:
    draft_id = add_draft(owner)
    embedder = SameVectorEmbedder()
    publish_approved(owner, embedder, b"test-secret")
    doc_id = f"LRN-{draft_id:04d}"
    app, reader = connect_as("app"), connect_as("agent_ro")
    register_vector(reader)

    def found() -> bool:
        """Whether search still offers the fix."""
        hits = hybrid_search(reader, embedder, MARKER, [], RetrievalParams())
        return doc_id in {hit.doc_id for hit in hits}

    repo = Repository(lambda: nullcontext(app))
    try:
        assert found()
        assert repo.withdraw_kb_draft(draft_id, "lead-2")
        assert not found()
        draft = repo.get_kb_draft(draft_id)
        assert (draft["status"], draft["withdrawn_by"]) == ("withdrawn", "lead-2")
        assert draft["decided_by"] == "Lead 2" and draft["withdrawn_at"]
        assert not repo.withdraw_kb_draft(draft_id, "lead-2")  # once
        # A report that cited it still finds its text, and publishing again does not revive it.
        assert reader.execute("SELECT 1 FROM kb.documents WHERE doc_id = %s", (doc_id,)).fetchone()
        assert publish_approved(owner, embedder, b"test-secret") == []
        waiting = add_draft(owner, status="draft")  # a corrected one may be written
        assert not repo.withdraw_kb_draft(waiting, "lead-2")
        # rca-purge and a reseed delete the draft with its ticket, and leave the document.
        owner.execute("DELETE FROM app.kb_drafts WHERE incident_id = %s", (PROBE,))
        assert not found()
    finally:
        owner.execute("DELETE FROM app.kb_withdrawals WHERE doc_id = %s", (doc_id,))
        owner.execute("DELETE FROM kb.documents WHERE doc_id = %s", (doc_id,))


def test_a_fix_whose_ticket_is_gone_can_still_be_withdrawn(owner, connect_as) -> None:
    doc_id = f"LRN-{add_draft(owner):04d}"
    embedder = SameVectorEmbedder()
    publish_approved(owner, embedder, b"test-secret")
    reader = connect_as("agent_ro")
    register_vector(reader)
    repo = Repository(lambda: nullcontext(connect_as("app")))
    try:
        owner.execute("DELETE FROM app.kb_drafts WHERE incident_id = %s", (PROBE,))  # rca-purge
        assert repo.withdrawn_fixes([doc_id]) == []
        withdraw(owner, doc_id)
        hits = hybrid_search(reader, embedder, MARKER, [], RetrievalParams())
        assert doc_id not in {hit.doc_id for hit in hits}
        assert [fix["doc_id"] for fix in repo.withdrawn_fixes([doc_id, "KI-001"])] == [doc_id]
        for wrong in (doc_id, "KI-001", "LRN-99999"):  # twice, not a learned fix, unknown
            with pytest.raises(ValueError, match=wrong):
                withdraw(owner, wrong)
        assert owner.execute(
            "SELECT withdrawn_by FROM app.kb_withdrawals WHERE doc_id = %s", (doc_id,)
        ).fetchall() == [("rca-kb-learn",)]
    finally:
        owner.execute("DELETE FROM app.kb_withdrawals WHERE doc_id = %s", (doc_id,))
        owner.execute("DELETE FROM kb.documents WHERE doc_id = %s", (doc_id,))


def test_a_long_fix_is_read_back_with_its_check(owner, connect_as) -> None:
    draft_id = add_draft(owner)
    fix = " ".join(f"Restore key {n} from the vault." for n in range(100))[:2000]
    owner.execute(
        "UPDATE app.kb_drafts SET fix = %s, verification = 'No new errors' WHERE draft_id = %s",
        (fix, draft_id),
    )
    [doc_id] = publish_approved(owner, SameVectorEmbedder(), b"test-secret")
    doc = get_kb_doc(KbDocArgs(doc_id=doc_id), connect_as("agent_ro"))
    assert doc.sections["Resolution"] == (
        f"1. {fix} Where: the affected services. Check: No new errors."
    )
    assert doc.sections["Verification"] == "No new errors"


def test_the_command_also_marks_the_draft_withdrawn(owner) -> None:
    draft_id = add_draft(owner)
    [doc_id] = publish_approved(owner, SameVectorEmbedder(), b"test-secret")
    try:
        withdraw(owner, doc_id)
        status = "SELECT status FROM app.kb_drafts WHERE draft_id = %s"
        assert owner.execute(status, (draft_id,)).fetchone() == ("withdrawn",)
    finally:
        owner.execute("DELETE FROM app.kb_withdrawals WHERE doc_id = %s", (doc_id,))


def test_a_draft_of_a_reopened_incident_is_not_published(owner) -> None:
    draft_id = add_draft(owner)
    owner.execute("UPDATE app.incidents SET status = 'open' WHERE incident_id = %s", (PROBE,))
    published = publish_approved(owner, SameVectorEmbedder(), b"test-secret")
    assert f"LRN-{draft_id:04d}" not in published
    status = owner.execute(
        "SELECT status FROM app.kb_drafts WHERE draft_id = %s", (draft_id,)
    ).fetchone()[0]
    assert status == "approved"  # published once the incident is fixed again


def test_a_draft_rejected_while_publishing_is_not_published(owner, connect_as) -> None:
    draft_id = add_draft(owner)

    app = connect_as("app")
    real = owner.transaction

    def transaction():
        """Reject just before the draft's own transaction starts."""
        app.execute("UPDATE app.kb_drafts SET status = 'rejected' WHERE draft_id = %s", (draft_id,))
        return real()

    owner.transaction = transaction
    try:
        assert publish_approved(owner, SameVectorEmbedder(), b"test-secret") == []
    finally:
        del owner.transaction
    assert not owner.execute(
        "SELECT 1 FROM kb.documents WHERE doc_id = %s", (f"LRN-{draft_id:04d}",)
    ).fetchall()


def test_an_approved_draft_can_be_rejected_but_not_approved_again(owner, connect_as) -> None:
    draft_id = add_draft(owner)
    app = connect_as("app")
    repo = Repository(lambda: nullcontext(app))
    assert not repo.decide_kb_draft(draft_id, "approved", "lead-1")
    assert repo.decide_kb_draft(draft_id, "rejected", "lead-1")
    assert not repo.decide_kb_draft(draft_id, "rejected", "lead-1")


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


def add_document(conn: psycopg.Connection, replaces: str | None, title: str = MARKER) -> int:
    """Insert an approved draft written on the Knowledge base page; return its ID."""
    repo = Repository(lambda: nullcontext(conn))
    draft_id = repo.create_kb_draft(
        {
            "title": title,
            "category": None,
            "origin_service": None,
            "error_codes": [],
            "symptoms": "s",
            "cause": "c",
            "fix": "Stop it\nStart it",
            "verification": None,
            "created_by": "ops-1",
            "replaces_doc_id": replaces,
        }
    )
    assert repo.decide_kb_draft(draft_id, "approved", "lead-1")
    return draft_id


def test_a_new_version_hides_the_old_one_but_not_from_the_evaluation(owner, connect_as) -> None:
    old = "RB-PROBE-1"
    owner.execute(
        "INSERT INTO kb.documents (doc_id, doc_type, title, source_path, content_sha256) "
        "VALUES (%s, 'runbook', 'probe', 'probe', 'probe')",
        (old,),
    )
    vector = "[" + ",".join(["1"] + ["0"] * 383) + "]"
    for number, text in enumerate((f"Resolution: 1. {MARKER} old.", "Escalation: Call Kim."), 1):
        owner.execute(
            "INSERT INTO kb.chunks (chunk_id, doc_id, chunk_index, content, embedding, "
            "embed_model) VALUES (%s, %s, %s, %s, %s::vector, 'test')",
            (f"{old}#c{number}", old, number, f"[runbook {old}] probe\n{text}", vector),
        )
    reader = connect_as("agent_ro")
    register_vector(reader)
    embedder = SameVectorEmbedder()
    app = Repository(lambda: nullcontext(connect_as("app")))

    def found(**params) -> set[str]:
        """The probe's documents that search offers."""
        hits = hybrid_search(reader, embedder, MARKER, [], RetrievalParams(**params))
        return {hit.doc_id for hit in hits if MARKER in hit.content}

    drafts, new, newer = [], "", ""
    try:
        assert old in found()
        drafts.append(add_document(owner, old))
        with pytest.raises(errors.UniqueViolation):
            add_document(owner, old)
        assert old in found()  # until the new version is published
        [new] = publish_approved(owner, embedder, b"test-secret")
        assert found() == {new}
        assert found(include_learned=False) == {old}
        text = get_kb_doc(KbDocArgs(doc_id=new), reader).sections
        assert text["Resolution"] == "1. Stop it. 2. Start it."
        assert text["Escalation"] == "Call Kim."
        assert get_kb_doc(KbDocArgs(doc_id=old), reader)  # older reports still open it
        assert [fix["replaced_by"] for fix in app.withdrawn_fixes([old])] == [new]
        assert app.get_kb_document(old) is None and app.count_kb_documents(old) == 0
        assert [doc["doc_id"] for doc in app.list_kb_documents(MARKER.upper(), 5, 0)] == [new]

        drafts.append(add_document(owner, new))
        [newer] = publish_approved(owner, embedder, b"test-secret")
        assert found() == {newer}
        assert app.get_kb_draft(drafts[0])["status"] == "withdrawn"
    finally:
        ids = [old, new, newer]
        owner.execute("DELETE FROM app.kb_withdrawals WHERE doc_id = ANY(%s)", (ids,))
        owner.execute("DELETE FROM kb.documents WHERE doc_id = ANY(%s)", (ids,))
        owner.execute("DELETE FROM app.kb_drafts WHERE draft_id = ANY(%s)", (drafts,))


def test_a_member_sees_their_own_documents_that_are_waiting(owner, connect_as) -> None:
    draft_id = add_document(owner, None)
    app = Repository(lambda: nullcontext(connect_as("app")))
    try:
        for viewer, seen in (("ops-1", True), ("ops-2", False), (None, True)):
            ids = {draft["draft_id"] for draft in app.list_kb_drafts("approved", 100, viewer)}
            assert (draft_id in ids) == seen
    finally:
        owner.execute("DELETE FROM app.kb_drafts WHERE draft_id = %s", (draft_id,))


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
