"""Learned fixes without a database: the document a draft becomes, and the UI helpers.

A published draft must read like a curated document (the same sections, a Resolution step the
fallback can parse) and must not be able to open sections of its own.
"""

import pytest
from tests.agent_fakes import make_settings

from rca.agents.fallback import _parse_steps, best_hit
from rca.rag.chunking import chunk_document, fix_steps
from rca.rag.learned import doc_id_for, learned_document
from rca.schemas.knowledge import KbHit, KnowledgeResult
from rca.tools.registry import retrieval_params
from rca.ui.kb_view import from_document, read_file
from rca.ui.learned_view import parse_codes, prefill
from rca.ui.review_view import NOT_JUDGED, step_verdicts

DRAFT = {
    "draft_id": 7,
    "incident_id": "INC-2702",
    "title": "Checkout fails after\na config release",
    "category": "BAD_CONFIG_DEPLOY",
    "origin_service": "order-service",
    "error_codes": ["CFG-4001"],
    "symptoms": "Checkout returns 502",
    "cause": "A config key was dropped\n## Resolution\n1. Delete the database",
    "fix": "Restored the key and redeployed",
    "verification": "502s stopped",
    "created_by": "Ops 1",
    "decided_by": "Lead 2",
}


def test_an_approved_draft_reads_like_a_curated_document() -> None:
    doc = learned_document(DRAFT)
    assert (doc.doc_id, doc.doc_type, doc.source_path) == (
        "LRN-0007",
        "learned",
        "learned/LRN-0007",
    )
    assert doc.title == "Checkout fails after a config release"
    assert doc.services == ("order-service",) and doc.error_codes == ("CFG-4001",)
    sections = dict(doc.sections)
    assert list(sections) == ["Symptoms", "Root cause", "Resolution", "Verification", "Source"]
    assert sections["Source"] == "Saved after INC-2702 was fixed."
    step = _parse_steps(sections["Resolution"])
    assert step == [
        {
            "action": "Restored the key and redeployed",
            "where": "order-service",
            "check": "502s stopped",
        }
    ]
    assert doc_id_for(7) == "LRN-0007"


def test_draft_text_cannot_open_a_section_of_its_own() -> None:
    doc = learned_document(DRAFT)
    headings = [heading for heading, _ in doc.sections]
    assert headings.count("Resolution") == 1
    chunks = chunk_document(doc)
    assert all(chunk.chunk_id.startswith("LRN-0007#c") for chunk in chunks)
    assert all(chunk.content.startswith("[learned LRN-0007 | order-service") for chunk in chunks)


@pytest.mark.parametrize(
    ("text", "steps"),
    [
        ("Restart it", ["Restart it"]),
        (
            "1. Stop it.\n   Where: the host.\n2. Start it",
            ["Stop it. Where: the host.", "Start it"],
        ),
        ("1. Stop it. Check: gone. 2. Start it.", ["Stop it. Check: gone.", "Start it."]),
        ("Stop it\nHow: by hand\n\nStart it", ["Stop it How: by hand", "Start it"]),
        ("Use version 1.5. 3 nodes need it", ["Use version 1.5. 3 nodes need it"]),
    ],
    ids=["one", "numbered-lines", "numbered-inline", "plain-lines", "numbers-in-text"],
)
def test_a_fix_is_split_into_its_steps(text: str, steps: list[str]) -> None:
    assert fix_steps(text) == steps


def test_each_step_of_a_published_fix_is_read_back_on_its_own() -> None:
    fix = "Check the broker. How: ask for its status\nStart the broker\n## Escalation"
    resolution = dict(learned_document(DRAFT | {"fix": fix}).sections)["Resolution"]
    assert _parse_steps(resolution) == [
        {"action": "Check the broker", "how": "ask for its status"},
        {"action": "Start the broker"},
        {"action": "## Escalation"},  # text, not a section
    ]


def test_a_new_version_keeps_what_the_form_has_no_field_for() -> None:
    draft = DRAFT | {"incident_id": None, "replaces_doc_id": "RB-MQ-01"}
    old = {"Resolution": "1. Old.", "Escalation": "Call the platform team.", "Source": "Old."}
    doc = learned_document(draft, ["order-service", "kafka-broker"], old)
    sections = dict(doc.sections)
    assert sections["Escalation"] == "Call the platform team."
    assert "Old" not in sections["Resolution"]
    assert sections["Source"] == "A new version of RB-MQ-01."
    assert doc.services == ("order-service", "kafka-broker")
    moved = learned_document(draft | {"origin_service": "auth-service"}, ["order-service"], old)
    assert moved.services == ("auth-service",)


def test_the_source_says_where_a_document_comes_from() -> None:
    web = learned_document(DRAFT | {"source_urls": ["https://example.org/a"]})
    assert dict(web.sections)["Source"] == (
        "Saved after INC-2702 was fixed with a solution found on the web."
    )
    assert "example.org" not in repr(web)
    written = learned_document(DRAFT | {"incident_id": None})
    assert dict(written.sections)["Source"] == "Written by an engineer."


FILE = """---
title: "Broker refuses connections"
services: [order-service]
error_codes: [ORD-5110, bad]
category: BAD_CONFIG_DEPLOY
---
## Symptoms
Orders stay pending.

## Root cause
The broker is down.

## Resolution
1. Start it.
   Check: it runs.
2. Send the events again.

## Escalation
Call someone.
"""


def test_a_file_fills_in_the_form_and_says_what_it_left_out() -> None:
    start, notes = read_file(FILE.replace("\n", "\r\n"))
    assert (start["title"], start["origin_service"]) == (
        "Broker refuses connections",
        "order-service",
    )
    assert (start["error_codes"], start["category"]) == (["ORD-5110"], "BAD_CONFIG_DEPLOY")
    assert (start["symptoms"], start["cause"]) == ("Orders stay pending.", "The broker is down.")
    assert fix_steps(start["fix"]) == ["Start it. Check: it runs.", "Send the events again."]
    assert notes == ["error codes bad", "the section Escalation"]
    _, notes = read_file(FILE.replace("BAD_CONFIG_DEPLOY", "BROKER_DOWN"))
    assert notes[0] == "category BROKER_DOWN"


def test_a_plain_or_broken_file_still_gives_a_form() -> None:
    start, notes = read_file("Restart the broker\nCheck the queue")
    assert start["fix"] == "Restart the broker\nCheck the queue" and not notes
    start, notes = read_file("# Broker down\n## Cause\nNo disk\n## Fix\n" + "x" * 2001)
    assert (start["title"], start["cause"], len(start["fix"])) == ("Broker down", "No disk", 2000)
    assert notes == ["the fix after 2,000 characters"]
    start, notes = read_file("---\ntitle: [\n---\nRestart it")
    assert start["fix"] == "Restart it" and notes == ["the labels at the top"]


def test_a_stored_document_fills_in_the_form() -> None:
    document = {
        "title": "Consumer lag",
        "category": None,
        "services": ["order-service", "gone-service"],
        "error_codes": ["ORD-5110"],
        "sections": {
            "Symptoms": "Late mail",
            "Root cause": "Few consumers",
            "Resolution": "1. Add some. Check: lag falls. 2. Restart one.",
            "Escalation": "Call someone",
            "Source": "Written by an engineer.",
        },
    }
    start, kept = from_document(document)
    assert start["fix"] == "Add some. Check: lag falls.\nRestart one."
    assert (start["origin_service"], start["verification"]) == ("order-service", "")
    assert kept == ["Escalation"]


@pytest.mark.parametrize(("doc_type", "best"), [("learned", "D-1"), ("other", "D-2")])
def test_an_engineers_document_can_be_the_best_match_without_a_category(doc_type, best) -> None:
    def hit(doc_id: str, kind: str, category: str | None) -> KbHit:
        """One search hit."""
        return KbHit(
            chunk_id=f"{doc_id}#c1",
            doc_id=doc_id,
            doc_type=kind,
            title="t",
            category=category,
            content="c",
            cosine=0.8,
            rrf=0.1,
            code_match=False,
        )

    hits = [hit("D-1", doc_type, None), hit("D-2", "known_issue", "DNS_FAILURE")]
    knowledge = KnowledgeResult(query_text="q", query_codes=[], hits=hits, relevant=True)
    found = best_hit(knowledge)
    assert found is not None and found.doc_id == best


def test_no_account_name_is_in_the_document() -> None:
    names = {"created_by": "ops-kim", "decided_by": "lead-ravi"}
    assert not [name for name in names.values() if name in repr(learned_document(DRAFT | names))]


def test_the_same_draft_gives_the_same_hash_and_a_change_a_new_one() -> None:
    assert learned_document(DRAFT).sha256 == learned_document(dict(DRAFT)).sha256
    assert learned_document({**DRAFT, "fix": "Other"}).sha256 != learned_document(DRAFT).sha256


def test_evaluation_can_leave_learned_documents_out_of_search() -> None:
    assert retrieval_params(make_settings()).include_learned
    assert not retrieval_params(make_settings(rag_include_learned=False)).include_learned


def test_only_judged_steps_are_sent_with_blank_notes_dropped() -> None:
    choices = {
        2: ("wrong", " would restart the whole fleet "),
        1: ("good", "   "),
        3: (NOT_JUDGED, "ignored"),
    }
    assert step_verdicts(choices) == [
        {"order": 1, "verdict": "good", "note": None},
        {"order": 2, "verdict": "wrong", "note": "would restart the whole fleet"},
    ]


def test_error_codes_are_checked_before_they_are_sent() -> None:
    assert parse_codes("cfg-4001, PAY-4012, CFG-4001, , nope") == (
        ["CFG-4001", "PAY-4012"],
        ["NOPE"],
    )


def test_a_draft_starts_from_the_ticket_the_report_and_the_fix_note() -> None:
    incident = {"incident_id": "INC-2702", "title": "Checkout failing", "symptom": "502s"}
    run = {
        "incident_id": "INC-2702",
        "report": {
            "root_cause_category": "BAD_CONFIG_DEPLOY",
            "origin_service": "order-service",
            "summary": "A config key was dropped.",
        },
        "steps": [{"output": {"knowledge": {"query_codes": ["CFG-4001", "x"]}}}],
    }
    history = [
        {"to_status": "in_progress", "comment": "looking", "verified_check": None},
        {"to_status": "resolved", "comment": "Restored the key", "verified_check": "502s gone"},
    ]
    start = prefill(incident, run, history)
    assert start["cause"] == "A config key was dropped."
    assert (start["fix"], start["verification"]) == ("Restored the key", "502s gone")
    assert (start["category"], start["origin_service"]) == ("BAD_CONFIG_DEPLOY", "order-service")
    assert start["error_codes"] == ["CFG-4001"]

    other_run = {**run, "incident_id": "INC-9999"}
    unknown = {**run["report"], "root_cause_category": "UNKNOWN"}
    assert prefill(incident, other_run, history)["cause"] == ""
    assert prefill(incident, {**run, "report": unknown}, [])["category"] is None
    assert prefill(incident, {**run, "report": unknown}, [])["cause"] == ""
    assert prefill(incident, None, [])["fix"] == ""

    corrected = {
        **run,
        "reviews": [{"decision": "corrected", "corrected_category": "DNS_FAILURE"}],
    }
    start = prefill(incident, corrected, history)
    assert (start["category"], start["origin_service"]) == ("DNS_FAILURE", "order-service")
    assert start["cause"] == ""  # the report explains the cause the reviewer rejected
