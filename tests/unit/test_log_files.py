"""Log files: CSV and JSON records, their columns, and what cannot be read."""

import csv
import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from rca.services.log_files import UnreadableFile, read_records, usual_columns
from rca.services.pasted_logs import ASSUMED, MAX_ENTRIES, MAX_ENTRY_CHARS, Paste, read_paste
from rca.taxonomy import ServiceId

REPORTED = datetime(2026, 11, 2, 10, 48, tzinfo=UTC)
AT = datetime(2026, 11, 2, 10, 41, 7, tzinfo=UTC)
RECORD = {
    "timestamp": "2026-11-02T10:41:07Z",
    "level": "error",
    "service": "payment-service",
    "message": "no free connection",
    "error_code": "PAY-4012",
}


def read(text: str, file_format: str, columns: dict | None = None) -> Paste:
    """The file read with the defaults of these tests."""
    zone = ZoneInfo("Asia/Kolkata")
    default = ServiceId("order-service")
    return read_paste(text, REPORTED, default, zone, b"test-secret", file_format, columns)


def as_csv(separator: str) -> str:
    """The record as a file with one row."""
    return "\n".join(separator.join(part) for part in (RECORD, RECORD.values()))


@pytest.mark.parametrize(
    ("text", "file_format"),
    [
        (as_csv(","), "csv"),
        ("\ufeff" + as_csv(";").replace("\n", "\r\n"), "csv"),
        (as_csv("\t"), "csv"),
        (json.dumps([RECORD], indent=2), "json"),
        (json.dumps(RECORD), "json"),
        (json.dumps(RECORD) + "\n\n", "json"),
        (json.dumps({"total": 1, "logs": [RECORD]}), "json"),
        (
            json.dumps(
                {
                    "@timestamp": RECORD["timestamp"],
                    "log": {"level": "error"},
                    "service": {"name": "payment-service"},
                    "message": RECORD["message"],
                    "error": {"code": "PAY-4012"},
                }
            ),
            "json",
        ),
    ],
    ids=["comma", "semicolon", "tab", "list", "one", "lines", "wrapped", "nested"],
)
def test_the_same_record_is_read_from_every_kind_of_file(text: str, file_format: str) -> None:
    (entry,) = read(text, file_format).entries
    assert (entry.ts, entry.level, entry.service.value) == (AT, "ERROR", "payment-service")
    assert (entry.message, entry.error_code) == ("no free connection", "PAY-4012")


def test_a_cell_may_hold_line_breaks_and_commas() -> None:
    (entry,) = read('msg,ts\n"failed, twice\n  at line 3",2026-11-02T10:41:07Z', "csv").entries
    assert entry.message == "failed, twice\n  at line 3" and entry.ts == AT


@pytest.mark.parametrize(
    "written",
    ["1793616067", "1793616067000", "2026-11-02 16:11:07", "2026-11-02T10:41:07+00:00", "16:11:07"],
)
def test_ways_to_write_a_time_in_a_column(written: str) -> None:
    (entry,) = read(f"msg,time\nfailed,{written}", "csv").entries
    assert entry.ts == AT and not entry.time_assumed


def test_a_time_without_seconds_is_enough_in_a_column() -> None:
    (entry,) = read("msg,time\nfailed,2026-11-02 16:11", "csv").entries
    assert entry.ts == AT.replace(second=0)


@pytest.mark.parametrize("written", ["", "soon", "02/11/2026 16:11:07", "9999999999999999999"])
def test_a_time_that_cannot_be_trusted_is_assumed(written: str) -> None:
    (entry,) = read(f"msg,time\nfailed,{written}", "csv").entries
    assert entry.ts == REPORTED and entry.message == ASSUMED + "failed"


def test_rows_that_cannot_be_read_are_counted_and_unknown_systems_named() -> None:
    paste = read("msg,app\nfailed,my-app\nfailed\nfailed,a,b\n,my-app\nfailed,", "csv")
    assert len(paste.entries) == 2 and paste.skipped == 3
    assert paste.unknown_systems == ["my-app"]
    assert {entry.service.value for entry in paste.entries} == {"order-service"}
    assert read('{"msg": "a"}\nnot json\n[1]\n', "json").skipped == 2


def test_columns_with_other_names_are_asked_for_and_then_used() -> None:
    text = "Quand,Texte\n2026-11-02T10:41:07Z,failed"
    paste = read(text, "csv")
    assert paste.entries == [] and paste.names == ["Quand", "Texte"] and paste.columns == {}
    (entry,) = read(text, "csv", {"message": "Texte", "time": "Quand"}).entries
    assert (entry.message, entry.ts) == ("failed", AT)
    assert usual_columns(["Log.Level", "log_level", "MSG"]) == {
        "level": "Log.Level",
        "message": "MSG",
    }


@pytest.mark.parametrize("text", ["", "hello", "[]", "[1, 2]", "[" * 100_000, '"x"', "{"])
def test_what_is_not_a_json_log_is_refused(text: str) -> None:
    with pytest.raises(UnreadableFile):
        read(text, "json")


def test_a_csv_cell_over_the_readers_limit_is_refused_not_a_crash() -> None:
    before = csv.field_size_limit(131_072)  # Python's default; the importer's module raises it
    try:
        with pytest.raises(UnreadableFile):
            read("msg\n" + "x" * 200_000, "csv")
    finally:
        csv.field_size_limit(before)


def test_a_long_file_is_read_just_past_the_limit_so_it_can_be_refused() -> None:
    assert len(read_records("msg\n" + "a\n" * 50, "csv", 10).rows) == 11
    assert len(read_records('{"msg": 1}\n' * 50, "json", 10).rows) == 11
    assert len(read("msg\n" + "a\n" * (MAX_ENTRIES + 5), "csv").entries) == MAX_ENTRIES + 1


def test_a_cut_entry_does_not_keep_half_a_private_value() -> None:
    start = "x " * (MAX_ENTRY_CHARS // 2 - 5)
    for text in (start + "someone@example.com and more", start + "4111 1111 1111 1111 and more"):
        (entry,) = read("ERROR " + text, "text").entries
        assert entry.message.endswith(" (cut here)")
        assert "someone" not in entry.message and "4111" not in entry.message
