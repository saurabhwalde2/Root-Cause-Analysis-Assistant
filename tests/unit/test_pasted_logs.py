"""Reading pasted log text: what becomes an entry, and what is found in it."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from rca.services.pasted_logs import ASSUMED, Entry, Paste, read_paste
from rca.taxonomy import ServiceId

REPORTED = datetime(2026, 11, 2, 10, 48, tzinfo=UTC)
IST = ZoneInfo("Asia/Kolkata")
DEFAULT = ServiceId("order-service")


def read(text: str, reported: datetime = REPORTED, zone: ZoneInfo = IST) -> Paste:
    """The text read with the defaults of these tests."""
    return read_paste(text, reported, DEFAULT, zone, b"test-secret")


def only(text: str, **kwargs) -> Entry:
    """The one entry in `text`."""
    (entry,) = read(text, **kwargs).entries
    return entry


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("2026-11-02T10:41:07.412Z", "10:41:07.412"),
        ("2026-11-02 10:41:07,412 UTC", "10:41:07.412"),
        ("2026-11-02 16:11:07", "10:41:07.000"),  # no zone: read as IST
        ("2026-11-02T12:41:07+02:00", "10:41:07.000"),
        ("2026/11/02 16:11:07", "10:41:07.000"),
        ("02/Nov/2026:16:11:07 +0530", "10:41:07.000"),
        ("Nov  2 16:11:07", "10:41:07.000"),
        ("16:11:07", "10:41:07.000"),
        ("04:11:07 PM", "10:41:07.000"),
        ("2026-11-02 4:11:07.5 pm", "10:41:07.500"),
    ],
)
def test_common_ways_to_write_a_time(written: str, expected: str) -> None:
    for text in (f"{written} ERROR failed", f"[{written}] ERROR failed"):
        entry = only(text)
        assert f"{entry.ts:%Y-%m-%d %H:%M:%S.%f}"[:-3] == f"2026-11-02 {expected}"
        assert entry.message == "ERROR failed" and not entry.time_assumed


def test_a_missing_date_is_the_one_nearest_to_the_report() -> None:
    just_after_midnight = datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
    utc = ZoneInfo("UTC")
    for text in ("23:58:00 ERROR failed", "Dec 31 23:58:00 ERROR failed"):
        entry = only(text, reported=just_after_midnight, zone=utc)
        assert entry.ts == datetime(2025, 12, 31, 23, 58, tzinfo=UTC)


@pytest.mark.parametrize(
    "text",
    [
        "ERROR failed",
        "03/04/2026 10:41:07 ERROR failed",  # March or April?
        "2026-11-02 25:99:00 ERROR failed",
        "2026-02-30 10:41:07 ERROR failed",
        "Foo 12 10:41:07 ERROR failed",
        "2999-01-01 10:41:07 ERROR failed",
        "1999-01-01 10:41:07 ERROR failed",
    ],
)
def test_without_a_usable_time_the_report_time_is_used_and_said(text: str) -> None:
    entry = only(text)
    assert entry.time_assumed and entry.ts == REPORTED
    assert entry.message.startswith(ASSUMED) and "failed" in entry.message


def test_a_stack_trace_stays_with_its_line() -> None:
    paste = read(
        "2026-11-02 16:11:07 ERROR request failed\r\n"
        "Traceback (most recent call last):\r\n"
        '  File "app.py", line 3, in run\r\n'
        "ValueError: bad amount\r\n"
        "\r\n"
        "2026-11-02 16:11:09 INFO next request\r\n"
    )
    first, second = paste.entries
    assert first.message.endswith("ValueError: bad amount") and first.level == "ERROR"
    assert (second.level, second.message) == ("INFO", "INFO next request")
    assert paste.without_time == 0


def test_error_text_alone_is_one_entry() -> None:
    entry = only("Traceback (most recent call last):\n  File x\nTimeoutError: no answer")
    assert entry.level == "ERROR" and entry.service == DEFAULT and entry.time_assumed


@pytest.mark.parametrize(
    ("text", "service"),
    [
        ("payment-service ERROR no answer from postgres-payments", "payment-service"),
        ("ERROR payment-service: no answer", "payment-service"),
        ("ERROR [payment-service] no answer", "payment-service"),
        ('{"service": "payment-service", "level": "error", "msg": "x"}', "payment-service"),
        ("ERROR no answer from redis-cache", "order-service"),  # named, but it did not write this
        ("ERROR PAY-4012 no free connection", "payment-service"),  # the code's owner
        ("my-own-app ERROR no answer", "order-service"),
    ],
)
def test_the_system_is_the_one_that_wrote_the_line(text: str, service: str) -> None:
    assert only(text).service == ServiceId(service)


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("16:11:07 WARNING slow", "WARN"),
        ("16:11:07 CRITICAL down", "FATAL"),
        ('16:11:07 {"level":"error","msg":"x"}', "ERROR"),
        ("16:11:07 INFO retry after ERROR", "INFO"),
        ("16:11:07 connection refused", "ERROR"),
        ("16:11:07 PAY-4012", "ERROR"),
        ("16:11:07 started", "INFO"),
    ],
)
def test_the_level_is_read_or_guessed(text: str, level: str) -> None:
    assert only(text).level == level


def test_only_known_codes_count_and_private_values_are_masked() -> None:
    entry = only("16:11:07 ERROR UTF-8000 PAY-4012 for someone@example.com")
    assert entry.error_code == "PAY-4012"
    paste = read("16:11:07 ERROR for someone@example.com")
    assert paste.masked == 1 and "someone@example.com" not in paste.entries[0].message
    assert only("16:11:07 ERROR UTF-8000").error_code is None


def test_lines_of_one_request_share_a_hashed_trace_id() -> None:
    first, second = read(
        "16:11:07 ERROR trace_id=abc123def failed\n16:11:08 ERROR trace_id=abc123def failed"
    ).entries
    assert first.correlation_id == second.correlation_id
    assert first.correlation_id.startswith("c-") and "abc123def" not in first.correlation_id


def test_blank_text_colours_and_the_hash() -> None:
    assert read(" \n\n").entries == []
    assert only("\x1b[31mERROR\x1b[0m failed").message == ASSUMED + "ERROR failed"
    assert read("ERROR a").text_hash == read("ERROR a\n").text_hash != read("ERROR b").text_hash
