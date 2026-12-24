"""The UI's wording helpers: escaping, references in plain words, sentence starts."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from rca.ui import text as ui_text
from rca.ui.text import (
    agreed_diagnosis,
    category_name,
    label_safe,
    local_time,
    reference,
    sentence_start,
    short_time,
    split_refs,
    zone_label,
)

REFERENCES = {
    "kb:KI-001#c3": {
        "kind": "document",
        "doc_id": "KI-001",
        "doc_type": "Known issue",
        "title": "401 spike after signing key rotation without overlap",
        "section": "Resolution",
    },
    "log:5551": {
        "kind": "log",
        "ts": "2026-11-01T04:17:41Z",
        "service": "auth-service",
        "code": "AUTH-4010",
        "message": "Could not verify the login token",
    },
    "chg:CHG-108": {
        "kind": "change",
        "change_id": "CHG-108",
        "change_type": "key_rotation",
        "service": "auth-service",
        "ts": "2026-11-01T04:14:00Z",
    },
}


def test_markdown_in_values_is_escaped_for_labels() -> None:
    text = "[link](http://evil.test) **bold** <b>"
    escaped = label_safe(text)
    assert "\\[link\\]" in escaped and "\\*\\*bold\\*\\*" in escaped and "\\<b\\>" in escaped


def test_references_read_as_plain_words() -> None:
    document = reference("kb:KI-001#c3", REFERENCES)
    assert document == (
        "Known issue KI-001 “401 spike after signing key rotation without overlap”, "
        "Resolution section"
    )
    log = reference("log:5551", REFERENCES)
    assert log.startswith("Log line 5551, auth-service at 09:47:41: AUTH-4010 Could not verify")
    assert reference("chg:CHG-108", REFERENCES).startswith("Change CHG-108: key rotation on")
    assert reference("kb:KI-999#c1", REFERENCES) == "kb:KI-999#c1"  # unknown: the ID as is


def test_reference_ids_are_lifted_out_of_a_sentence() -> None:
    text, refs = split_refs("Key rotated just before [chg:CHG-108, log:5551].")
    assert text == "Key rotated just before." and refs == ["chg:CHG-108", "log:5551"]


@pytest.mark.parametrize(
    ("sentence", "shown", "refs"),
    [
        ("Volume D is 94% full (log:68630).", "Volume D is 94% full.", ["log:68630"]),
        ("The fix (kb:KI-1#c1, log:2) worked.", "The fix worked.", ["kb:KI-1#c1", "log:2"]),
        ("SSO logs (log:1) and DIR logs (log:2) (log:1, log:2).", "SSO logs and DIR logs.", None),
        ("It was slow (origin).", "It was slow (origin).", []),
        ("It timed out (5 s, see log:7).", "It timed out (5 s, see).", ["log:7"]),
    ],
)
def test_references_in_round_brackets_leave_no_empty_brackets(sentence, shown, refs) -> None:
    text, found = split_refs(sentence)
    assert text == shown and found == (["log:1", "log:2"] if refs is None else refs)


def test_sentence_start_leaves_service_ids_alone() -> None:
    assert sentence_start("publish the key") == "Publish the key"
    assert sentence_start("auth-service, the key set") == "auth-service, the key set"


def test_every_category_has_a_plain_name() -> None:
    assert category_name("AUTH_KEY_MISMATCH") == "A key or secret does not match"
    assert category_name("ADDRESS_POOL_EXHAUSTED") == "No free network addresses or ports left"
    assert category_name(None) == "Cause not found in the knowledge base"


def test_alert_boxes_show_names_and_errors_as_typed(monkeypatch) -> None:
    import streamlit as st

    from rca.ui import report_view

    shown: list[str] = []
    monkeypatch.setattr(st, "warning", shown.append)
    monkeypatch.setattr(st, "error", shown.append)
    run = {
        "status": "awaiting_review",
        "withdrawn_fixes": [{"doc_id": "[x](http://evil.example)", "withdrawn_at": None}],
        "report": {"deterministic": False},
        "error": "ToolError: ![img](http://evil.example/p.png)",
    }
    report_view._warnings(run)
    assert len(shown) == 2
    assert all("](http" not in text for text in shown)  # no live link or image
    assert r"\[x\]\(http://evil\.example\)" in shown[0]


def test_a_short_time_leaves_out_this_year_only(monkeypatch) -> None:
    monkeypatch.setattr(ui_text, "ZONE", ZoneInfo("Asia/Kolkata"))
    year = datetime.now(ZoneInfo("Asia/Kolkata")).year
    assert short_time(f"{year}-11-04T14:52:30Z") == "4 Nov, 20:22"
    assert short_time("2001-11-04T14:52:30Z") == "4 Nov 2001, 20:22"
    assert short_time(None) == ""


@pytest.mark.parametrize(
    ("found", "deterministic", "reason"),
    [
        ({"log_findings": {"total_events": 0}}, True, "no logs to read"),
        ({"knowledge": {"relevant": False}}, True, "no known problem matched"),
        (
            {"knowledge": {"relevant": True, "origin_code": "NET-1", "origin_code_known": False}},
            False,
            "mentions the first error, NET-1",
        ),
        ({"correlation": {"pattern": "unclear"}}, False, "unclear where the failure started"),
        ({"verification": {"unsupported_claims": ["x"]}}, False, "the fact check found"),
        ({"knowledge": {"relevant": True}}, True, "fixed rules wrote this report"),
        ({"knowledge": {"relevant": True}}, False, "doubts about its own answer"),
    ],
)
def test_a_low_confidence_gives_the_reason_of_this_report(found, deterministic, reason) -> None:
    from rca.ui.report_view import low_reason

    run = {"steps": [{"output": found}], "report": {"deterministic": deterministic}}
    assert reason in low_reason(run)


def test_an_unknown_cause_is_the_reason_for_low_confidence() -> None:
    from rca.ui.report_view import low_reason

    found = {"knowledge": {"relevant": True}}
    run = {"steps": [{"output": found}], "report": {"root_cause_category": "UNKNOWN"}}
    assert low_reason(run) == "it could not name the cause"


def test_a_correction_sends_only_what_the_reviewer_changed() -> None:
    from rca.ui.review_view import correction_fields

    report = {"root_cause_category": "DB_POOL_EXHAUSTION", "origin_service": "payment-service"}
    assert correction_fields(report, "DB_POOL_EXHAUSTION", "payment-service") == {}
    assert correction_fields(report, "CACHE_TIMEOUT", "payment-service") == {
        "corrected_category": "CACHE_TIMEOUT"
    }
    assert correction_fields(report, "DB_POOL_EXHAUSTION", "order-service") == {
        "corrected_origin": "order-service"
    }
    no_origin = {"root_cause_category": "UNKNOWN", "origin_service": None}
    assert correction_fields(no_origin, "UNKNOWN", None) == {}  # nothing chosen, nothing sent


def test_the_latest_review_decides_the_agreed_diagnosis() -> None:
    report = {"root_cause_category": "DISK_FULL", "origin_service": "file-server"}
    correction = {"decision": "corrected", "corrected_origin": "directory-service"}
    assert agreed_diagnosis({"report": report}) == ("DISK_FULL", "file-server", False)
    assert agreed_diagnosis({"report": report, "reviews": [correction]}) == (
        "DISK_FULL",
        "directory-service",
        True,
    )
    approved_later = {"report": report, "reviews": [correction, {"decision": "approved"}]}
    assert agreed_diagnosis(approved_later) == ("DISK_FULL", "file-server", False)


@pytest.mark.parametrize(
    ("zone", "shown", "label"),
    [
        ("Asia/Kolkata", "01 Jul 2026, 17:30:00 IST", "IST"),
        ("UTC", "01 Jul 2026, 12:00:00 UTC", "UTC"),
        ("Europe/London", "01 Jul 2026, 13:00:00 BST", "Europe/London"),  # GMT in winter
    ],
)
def test_times_follow_the_display_time_zone(monkeypatch, zone: str, shown: str, label: str) -> None:
    monkeypatch.setattr(ui_text, "ZONE", ZoneInfo(zone))
    assert local_time("2026-07-01T12:00:00Z") == shown
    assert zone_label(ZoneInfo(zone)) == label
