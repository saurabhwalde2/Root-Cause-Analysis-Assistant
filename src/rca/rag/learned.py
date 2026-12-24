"""Publish approved known-problem drafts to the knowledge base (`rca-kb-learn`).

A draft is written by an engineer, after an incident is fixed or on the Knowledge base page, and
approved by a person in the UI. This job, run as rca_owner like the seed job, turns each approved
draft into a document of type `learned` with the usual sections, so search and the solution agent
use it like any other document. The API's role cannot write to the kb schema, so nothing reaches
the knowledge base without this step.

A draft can be a new version of a document. The old one is then left out of search but kept, so
reports that cite it still open.

The draft text was masked when it was stored and is masked again with the chunks. It stays
untrusted: the solution agent sees it inside the same untrusted-data tags as every document.
Evaluation runs leave learned documents out (`RAG_INCLUDE_LEARNED`), because a fix written
from an evaluation incident would hand the answer back to the evaluation.
"""

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Mapping, Sequence

import psycopg
from psycopg.rows import dict_row

from rca.config import Settings, get_settings
from rca.db.pool import connect
from rca.rag.chunking import KbDocument, fix_steps
from rca.rag.embedder import Embedder, make_embedder
from rca.rag.ingest import write_document
from rca.schemas.tools import KbDocArgs
from rca.tools.kb_tools import get_kb_doc

DOC_PREFIX = "LRN-"  # learned documents' IDs; retrieval filters on this prefix
PUBLISHER = "rca-kb-learn"  # who withdrew a document, when no person did
DRAFT_SECTIONS = ("Symptoms", "Root cause", "Resolution", "Verification", "Source")
_LABELLED = re.compile(r"\b(?:Where|How|Check):")


def doc_id_for(draft_id: int) -> str:
    """The knowledge-base ID of the document published from draft `draft_id`."""
    return f"{DOC_PREFIX}{draft_id:04d}"


def _one_line(text: str | None) -> str:
    """`text` on one line, so it cannot open a new section of the document."""
    return " ".join((text or "").split())


def _resolution(draft: dict) -> str:
    """The fix as numbered steps, which the solution agent and the fallback read as they read a
    curated document's. A single step without labels gets where to do it and how to check it."""
    steps = fix_steps(draft["fix"])
    if len(steps) == 1 and not _LABELLED.search(steps[0]):
        steps[0] += f" Where: {draft.get('origin_service') or 'the affected services'}."
        if draft.get("verification"):
            steps[0] += f" Check: {_one_line(draft['verification'])}."
    # A step marker is only found after the end of a sentence.
    return " ".join(
        f"{number}. {step if step.endswith(('.', ';')) else step + '.'}"
        for number, step in enumerate(steps, start=1)
    )


def _source(draft: dict) -> str:
    """Where the document comes from, without any person's name."""
    if draft.get("incident_id"):
        found = " with a solution found on the web" if draft.get("source_urls") else ""
        return f"Saved after {draft['incident_id']} was fixed{found}."
    if draft.get("replaces_doc_id"):
        return f"A new version of {draft['replaces_doc_id']}."
    return "Written by an engineer."


def learned_document(
    draft: dict,
    old_services: Sequence[str] = (),
    old_sections: Mapping[str, str] | None = None,
) -> KbDocument:
    """The knowledge-base document for an approved draft, in the curated documents' layout.

    `old_services` and `old_sections` are those of the document it replaces. Sections a draft
    has no field for, such as Escalation, are kept, and so are the other services if the
    starting service is still one of them.
    """
    sections = [
        ("Symptoms", _one_line(draft["symptoms"])),
        ("Root cause", _one_line(draft["cause"])),
        ("Resolution", _resolution(draft)),
    ]
    if draft.get("verification"):
        sections.append(("Verification", _one_line(draft["verification"])))
    # Who wrote and approved it stays in app.kb_drafts: the model can read this text.
    sections += [
        (heading, text)
        for heading, text in (old_sections or {}).items()
        if heading not in DRAFT_SECTIONS
    ]
    sections.append(("Source", _source(draft)))
    origin = draft.get("origin_service")
    services = (origin,) if origin else ()
    doc_id = doc_id_for(draft["draft_id"])
    content = json.dumps(
        {"sections": sections, "title": draft["title"], "codes": draft["error_codes"]},
        sort_keys=True,
    )
    return KbDocument(
        doc_id=doc_id,
        doc_type="learned",
        title=_one_line(draft["title"]),
        services=tuple(old_services) if origin in old_services else services,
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
    """Publish every approved draft; return the document IDs written.

    A document that a draft replaces is left out of search from then on. A draft of an incident
    that was reopened after approval stays approved and is skipped: the
    fix it describes did not hold. So is one a lead rejects meanwhile. Each draft is marked and
    published in one transaction, so a failure leaves it approved for the next run.
    """
    with conn.cursor(row_factory=dict_row) as cursor:
        drafts = cursor.execute(
            "SELECT d.draft_id, d.incident_id, d.title, d.category, d.origin_service, "
            "d.error_codes, d.symptoms, d.cause, d.fix, d.verification, d.replaces_doc_id, "
            "d.source_urls FROM app.kb_drafts d LEFT JOIN app.incidents i USING (incident_id) "
            "WHERE d.status = 'approved' AND (d.incident_id IS NULL OR i.status = 'resolved') "
            "ORDER BY d.draft_id"
        ).fetchall()
    published = []
    for draft in drafts:
        doc_id = doc_id_for(draft["draft_id"])
        with conn.transaction():
            # Marked first: the row is then locked, so it cannot be rejected halfway.
            marked = conn.execute(
                "UPDATE app.kb_drafts SET status = 'published', published_doc_id = %s, "
                "published_at = now() WHERE draft_id = %s AND status = 'approved'",
                (doc_id, draft["draft_id"]),
            ).rowcount
            if not marked:
                continue
            services, sections = _replaced(conn, draft["replaces_doc_id"])
            doc = learned_document(draft, services, sections)
            write_document(conn, doc, embedder, secret, max_chars, overlap)
            if draft["replaces_doc_id"]:
                _hide_old_version(conn, draft["replaces_doc_id"])
        published.append(doc_id)
    return published


def _replaced(conn: psycopg.Connection, doc_id: str | None) -> tuple[list[str], dict[str, str]]:
    """The services and sections of the document a draft replaces; empty if there is none."""
    doc = get_kb_doc(KbDocArgs(doc_id=doc_id), conn) if doc_id else None
    if doc is None:
        return [], {}
    services = conn.execute(
        "SELECT service_ids FROM kb.documents WHERE doc_id = %s", (doc_id,)
    ).fetchone()[0]
    return services, doc.sections


def _hide_old_version(conn: psycopg.Connection, doc_id: str) -> None:
    """Leave a replaced document out of search; its text stays for the reports that cite it."""
    conn.execute(
        "INSERT INTO app.kb_withdrawals (doc_id, withdrawn_by) VALUES (%s, %s) "
        "ON CONFLICT DO NOTHING",
        (doc_id, PUBLISHER),
    )
    conn.execute(
        "UPDATE app.kb_drafts SET status = 'withdrawn' "
        "WHERE published_doc_id = %s AND status = 'published'",
        (doc_id,),
    )


def withdraw(conn: psycopg.Connection, doc_id: str) -> None:
    """Take a published fix out of search for good, also when its draft is gone.

    `rca-purge` and a reseed delete the draft with its ticket, and the page can only withdraw a
    draft. Raises ValueError, and writes nothing, for an ID that is not a published fix or is
    already withdrawn.
    """
    with conn.transaction():
        added = conn.execute(
            "INSERT INTO app.kb_withdrawals (doc_id, withdrawn_by) "
            "SELECT doc_id, %s FROM kb.documents "
            "WHERE doc_id = %s AND doc_type = 'learned' ON CONFLICT DO NOTHING",
            (PUBLISHER, doc_id),
        ).rowcount
        if not added:
            raise ValueError(f"{doc_id} is not a published learned fix, or is already withdrawn")
        conn.execute(
            "UPDATE app.kb_drafts SET status = 'withdrawn' WHERE published_doc_id = %s", (doc_id,)
        )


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
    parser = argparse.ArgumentParser(
        prog="rca-kb-learn",
        description="Publish approved known-problem drafts to the knowledge base.",
    )
    parser.add_argument(
        "--withdraw",
        metavar="LRN-0001",
        help="publish nothing; take this fix out of search for good",
    )
    args = parser.parse_args(argv)
    if args.withdraw:
        with connect(get_settings(), "owner", autocommit=True) as conn:
            try:
                withdraw(conn, args.withdraw)
            except ValueError as exc:
                sys.exit(f"rca-kb-learn: {exc}")
        print(f"rca-kb-learn withdrew {args.withdraw}")
        return
    published = run(get_settings())
    if published:
        print("rca-kb-learn published: " + ", ".join(published))
    else:
        print("rca-kb-learn: no approved drafts to publish")


if __name__ == "__main__":
    main()
