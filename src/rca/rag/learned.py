"""Publish approved known-problem drafts to the knowledge base (`rca-kb-learn`).

A draft is written by an engineer after an incident is fixed, and approved by a person in the
UI. This job, run as rca_owner like the seed job, turns each approved draft into a document of
type `learned` with the usual sections, so search and the solution agent use it like any other
document. The API's role cannot write to the kb schema, so nothing reaches the knowledge base
without this step.

The draft text was masked when it was stored and is masked again with the chunks. It stays
untrusted: the solution agent sees it inside the same untrusted-data tags as every document.
Evaluation runs leave learned documents out (`RAG_INCLUDE_LEARNED`), because a fix written
from an evaluation incident would hand the answer back to the evaluation.
"""

import argparse
import hashlib
import json

import psycopg
from psycopg.rows import dict_row

from rca.config import Settings, get_settings
from rca.db.pool import connect
from rca.rag.chunking import KbDocument
from rca.rag.embedder import Embedder, make_embedder
from rca.rag.ingest import write_document

DOC_PREFIX = "LRN-"  # learned documents' IDs; retrieval filters on this prefix


def doc_id_for(draft_id: int) -> str:
    """The knowledge-base ID of the document published from draft `draft_id`."""
    return f"{DOC_PREFIX}{draft_id:04d}"


def _one_line(text: str | None) -> str:
    """`text` on one line, so it cannot open a new section of the document."""
    return " ".join((text or "").split())


def learned_document(draft: dict) -> KbDocument:
    """The knowledge-base document for an approved draft, in the curated documents' layout.

    The fix is one Resolution step, so the solution agent and the fallback read it the way
    they read a curated document's steps.
    """
    where = draft.get("origin_service") or "the affected services"
    step = f"1. {_one_line(draft['fix'])} Where: {where}."
    if draft.get("verification"):
        step += f" Check: {_one_line(draft['verification'])}."
    sections = [
        ("Symptoms", _one_line(draft["symptoms"])),
        ("Root cause", _one_line(draft["cause"])),
        ("Resolution", step),
    ]
    if draft.get("verification"):
        sections.append(("Verification", _one_line(draft["verification"])))
    sections.append(
        (
            "Source",
            f"Written by {draft['created_by']} after {draft['incident_id']} was fixed; "
            f"approved by {draft['decided_by']}.",
        )
    )
    doc_id = doc_id_for(draft["draft_id"])
    content = json.dumps(
        {"sections": sections, "title": draft["title"], "codes": draft["error_codes"]},
        sort_keys=True,
    )
    return KbDocument(
        doc_id=doc_id,
        doc_type="learned",
        title=_one_line(draft["title"]),
        services=(draft["origin_service"],) if draft.get("origin_service") else (),
        error_codes=tuple(draft.get("error_codes") or ()),
        category=draft.get("category"),
        sections=tuple(sections),
        source_path=f"learned/{doc_id}",
        sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


def publish_approved(
    conn: psycopg.Connection,
    embedder: Embedder,
    secret: bytes,
    max_chars: int = 1200,
    overlap: int = 150,
) -> list[str]:
    """Publish every approved draft whose incident is still fixed; return the document IDs written.

    A draft of an incident that was reopened after approval stays approved and is skipped: the
    fix it describes did not hold. Each draft is published and marked in one transaction, so a
    failure leaves it approved for the next run.
    """
    with conn.cursor(row_factory=dict_row) as cursor:
        drafts = cursor.execute(
            "SELECT d.draft_id, d.incident_id, d.title, d.category, d.origin_service, "
            "d.error_codes, d.symptoms, d.cause, d.fix, d.verification, d.created_by, "
            "d.decided_by FROM app.kb_drafts d JOIN app.incidents i USING (incident_id) "
            "WHERE d.status = 'approved' AND i.status = 'resolved' ORDER BY d.draft_id"
        ).fetchall()
    published = []
    for draft in drafts:
        doc = learned_document(draft)
        with conn.transaction():
            write_document(conn, doc, embedder, secret, max_chars, overlap)
            conn.execute(
                "UPDATE app.kb_drafts SET status = 'published', published_doc_id = %s, "
                "published_at = now() WHERE draft_id = %s",
                (doc.doc_id, draft["draft_id"]),
            )
        published.append(doc.doc_id)
    return published


def run(settings: Settings) -> list[str]:
    """Publish the approved drafts as rca_owner; return the document IDs written."""
    secret = settings.require("pseudonym_secret").encode()
    with connect(settings, "owner", autocommit=True) as conn:
        return publish_approved(
            conn,
            make_embedder(settings),
            secret,
            settings.chunk_max_chars,
            settings.chunk_overlap,
        )


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-kb-learn`."""
    argparse.ArgumentParser(
        prog="rca-kb-learn",
        description="Publish approved known-problem drafts to the knowledge base.",
    ).parse_args(argv)
    published = run(get_settings())
    if published:
        print("rca-kb-learn published: " + ", ".join(published))
    else:
        print("rca-kb-learn: no approved drafts to publish")


if __name__ == "__main__":
    main()
