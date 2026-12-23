"""Learned fixes without a database: the document a draft becomes, and the UI helpers.

A published draft must read like a curated document (the same sections, a Resolution step the
fallback can parse) and must not be able to open sections of its own.
"""

from tests.agent_fakes import make_settings

from rca.agents.fallback import _parse_steps
from rca.rag.chunking import chunk_document
from rca.rag.learned import doc_id_for, learned_document
from rca.tools.registry import retrieval_params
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
    assert prefill(incident, None, [])["fix"] == ""

    corrected = {
        **run,
        "reviews": [{"decision": "corrected", "corrected_category": "DNS_FAILURE"}],
    }
    start = prefill(incident, corrected, history)
    assert (start["category"], start["origin_service"]) == ("DNS_FAILURE", "order-service")
