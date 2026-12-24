"""rca-import without a database: mapping files, reading rows, masking, refusals."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from rca.importing.cli import describe
from rca.importing.load import ImportRefused, _records, read_documents
from rca.importing.mapping import (
    ChangeExport,
    IncidentExport,
    LogExport,
    MappingError,
    load_mapping,
)
from rca.importing.rows import (
    Report,
    RowError,
    RowReader,
    change_record,
    incident_record,
    log_record,
    read_rows,
)

ROOT = Path(__file__).resolve().parents[2]
SECRET = b"test-secret"
COLUMNS = {
    "ts": "time",
    "service": "app",
    "level": "lvl",
    "message": "msg",
    "error_code": "err",
    "correlation_id": "trace.id",
    "host": "host",
    "latency_ms": "ms",
    "http_status": "status",
}
LINE = {
    "time": "2026-12-01T10:00:00+05:30",
    "app": "payment-service",
    "lvl": "error",
    "msg": "charge failed",
}
KEY, TS, SERVICE, HOST, LEVEL, CODE, MESSAGE, TRACE, SPAN, STATUS, LATENCY, ATTRS = range(12)


def log_reader(**options: Any) -> RowReader:
    """A reader for log rows with the columns above."""
    export = LogExport(format="jsonl", columns=COLUMNS, **options)
    return RowReader(export, "my-system", SECRET, Report("logs"))


def test_a_log_line_is_translated_and_masked() -> None:
    reader = log_reader(
        levels={"CRITICAL": "FATAL"},
        services={"pay-prod": "payment-service"},
        codes={"E42": "PAY-5004"},
    )
    row = {
        **LINE,
        "app": "pay-prod",
        "lvl": "CRITICAL",
        "err": "E42",
        "msg": "failed for customer.one@example.com \x00",
        "trace": {"id": "4bf92f3577b34da6"},
        "host": "10.1.2.3",
        "ms": "12.6",
        "status": 502,
    }
    record = log_record(reader, row)
    assert record[TS] == datetime(2026, 12, 1, 4, 30, tzinfo=UTC)
    assert record[SERVICE : SERVICE + 1] == ("payment-service",)
    assert (record[LEVEL], record[CODE]) == ("FATAL", "PAY-5004")
    assert record[MESSAGE].startswith("failed for <EMAIL_")
    assert record[HOST].startswith("<IP_")
    assert (record[STATUS], record[LATENCY]) == (502, 13)
    # The trace tool accepts only this form, and the original ID is not stored.
    assert record[TRACE].startswith("c-") and len(record[TRACE]) == 14
    assert log_record(reader, row)[TRACE] == record[TRACE]
    assert reader.report.masked == {"EMAIL": 2, "IP": 2}


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"time": ""}, "ts is missing"),
        ({"time": "yesterday"}, "not a time"),
        ({"time": "2026-12-01 10:00:00"}, "no time zone"),
        ({"time": "1999-01-01T00:00:00Z"}, "before 2000"),
        ({"time": "2999-01-01T00:00:00Z"}, "in the future"),
        ({"app": "unknown-thing"}, "service is not in the catalog"),
        ({"lvl": "LOUD"}, "level is not one of ours"),
        ({"msg": " "}, "message is missing"),
    ],
)
def test_an_unusable_log_line_is_refused_without_quoting_it(
    change: dict[str, str], reason: str
) -> None:
    with pytest.raises(RowError) as caught:
        log_record(log_reader(), {**LINE, **change})
    assert reason in str(caught.value)
    for value in change.values():
        assert not value.strip() or value not in str(caught.value)


@pytest.mark.parametrize(
    "time", ["1796101200", "1796101200000", "1796101200000000", "2026-12-01T05:00:00.000000000Z"]
)
def test_epoch_and_nanosecond_times(time: str) -> None:
    assert log_record(log_reader(), {**LINE, "time": time})[TS] == datetime(
        2026, 12, 1, 5, tzinfo=UTC
    )


def test_a_time_without_a_zone_uses_the_mapping() -> None:
    reader = log_reader(timezone="Asia/Kolkata", time_format="%d/%m/%Y %H:%M")
    record = log_record(reader, {**LINE, "time": "01/12/2026 10:00"})
    assert record[TS] == datetime(2026, 12, 1, 4, 30, tzinfo=UTC)


def test_error_codes_come_from_the_line_or_a_rule() -> None:
    rules = [
        {"contains": "Pool Exhausted", "code": "PAY-4012"},
        {"contains": "timed out", "code": "ORD-5003", "service": "order-service"},
    ]
    reader = log_reader(code_rules=rules)

    def code(**change: str) -> str | None:
        return log_record(reader, {**LINE, **change})[CODE]

    assert code(msg="connection pool exhausted") == "PAY-4012"
    assert code(msg="connection pool exhausted", lvl="info") is None  # only failures get one
    assert code(msg="call timed out") is None  # the rule is for another service
    assert code(err="ZZZ-9999") == "ZZZ-9999"
    assert reader.report.notes["error code is not in the catalog (kept)"] == 1
    kept = log_record(reader, {**LINE, "err": "java.net.SocketException"})
    assert kept[CODE] is None
    assert json.loads(kept[ATTRS]) == {"source_code": "java.net.SocketException"}


def test_the_report_says_how_usable_the_lines_are() -> None:
    reader = log_reader()
    log_record(reader, {**LINE, "trace": {"id": "t1"}, "err": "PAY-4012", "ms": 5})
    log_record(reader, {**LINE, "trace": {"id": "t2"}})
    log_record(reader, {**LINE, "lvl": "fatal", "time": "2026-12-01T13:00:00+05:30"})
    log_record(reader, {**LINE, "lvl": "info"})
    with pytest.raises(RowError):
        log_record(reader, {**LINE, "msg": ""})  # a refused line does not count
    text = describe(reader.report, dry_run=True)
    assert "time range: 2026-12-01 04:30 to 2026-12-01 07:30 UTC (3.0 h)" in text
    assert "error lines: 3; 67% have a trace ID, 33% an error code" in text
    assert "response time: on 25% of all lines" in text


def test_the_report_copes_with_no_error_lines() -> None:
    reader = log_reader()
    assert "error lines" not in describe(reader.report, dry_run=True)
    log_record(reader, {**LINE, "lvl": "info"})
    assert "error lines: 0\n" in describe(reader.report, dry_run=True)


def test_blank_trace_ids_do_not_join_unrelated_lines() -> None:
    for blank in ("", "-", "null", "00000000000000000000000000000000"):
        assert log_record(log_reader(), {**LINE, "trace": {"id": blank}})[TRACE] is None


def test_bad_numbers_are_left_out_and_noted() -> None:
    reader = log_reader()
    record = log_record(reader, {**LINE, "lvl": "info", "ms": "nan", "status": "9999"})
    assert (record[LATENCY], record[STATUS]) == (None, None)
    assert reader.report.notes.total() == 2


def test_the_same_line_gets_the_same_key_and_a_repeat_its_own() -> None:
    first, second = log_reader(), log_reader()
    keys = [log_record(first, LINE)[KEY] for _ in range(2)]
    assert keys[0] != keys[1]  # two equal lines in one file are two events
    assert [log_record(second, LINE)[KEY] for _ in range(2)] == keys


def test_changes_get_an_id_reports_can_cite() -> None:
    columns = {"id": "id", "ts": "ts", "service": "app", "type": "kind", "notes": "notes"}
    export = ChangeExport(format="json", columns=columns, types={"release": "deploy"})
    reader = RowReader(export, "my-system", SECRET, Report("changes"))
    row = {"id": "rel/77", "ts": "2026-12-01T10:00:00Z", "app": "order-service", "kind": "release"}
    change = change_record(reader, {**row, "notes": "by customer.one@example.com"})
    assert change["type"] == "deploy"
    assert change["change_id"][:4] == "CHG-" and change["change_id"][4:].isdigit()
    assert change["details"]["notes"].startswith("by <EMAIL_")
    assert change_record(reader, {**row, "id": "CHG-311"})["change_id"] == "CHG-311"


def test_tickets_are_masked_and_cut_to_length() -> None:
    columns = {"id": "k", "title": "t", "symptom": "d", "severity": "p", "reported_at": "at"}
    export = IncidentExport(
        format="json", columns={**columns, "services": "c"}, severities={"P1": "SEV1"}
    )
    reader = RowReader(export, "my-system", SECRET, Report("incidents"))
    row = {"k": "OPS-12", "t": "Pay", "p": "P1", "at": "2026-12-01T10:00:00Z"}
    ticket = incident_record(
        reader, {**row, "d": "customer.one@example.com " + "x" * 3000, "c": "order-service, nope"}
    )
    assert ticket["external_ref"] == "my-system:OPS-12"
    assert ticket["severity"] == "SEV1"
    assert ticket["services"] == ["order-service"]
    assert ticket["symptom"].startswith("<EMAIL_") and len(ticket["symptom"]) == 2000
    assert reader.report.unknown_services == {"nope": 1}


# --------------------------------------------------------------------------- files
def test_csv_rows_with_the_wrong_number_of_cells_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "logs.csv"
    path.write_bytes(b'\xef\xbb\xbfa;b\n1;"two\nlines"\nonly-one\n1;2;3\n')
    export = LogExport(
        format="csv",
        delimiter=";",
        columns={"ts": "a", "service": "a", "level": "b", "message": "b"},
    )
    assert list(read_rows(path, export)) == [
        (1, {"a": "1", "b": "two\nlines"}),
        (2, None),
        (3, None),
    ]
    with pytest.raises(MappingError, match="no column named other"):
        export.columns["host"] = "other"
        list(read_rows(path, export))


def test_json_that_is_not_a_list_of_records_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "logs.json"
    export = LogExport(format="json", columns=COLUMNS)
    for text, problem in (("{", "not valid JSON"), ("{}", "expected a JSON list")):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(MappingError, match=problem):
            list(read_rows(path, export))


@pytest.mark.parametrize(("bad", "accepted"), [(5, True), (6, False), (100, False)])
def test_more_than_five_percent_refused_rows_refuses_the_file(
    tmp_path: Path, bad: int, accepted: bool
) -> None:
    path = tmp_path / "logs.jsonl"
    lines = ["not json: customer.one@example.com"] * bad + [json.dumps(LINE)] * (100 - bad)
    path.write_text("\n".join(lines), encoding="utf-8")
    reader = log_reader()
    records = _records(path, reader.export, reader, log_record)
    if accepted:
        assert len(list(records)) == 95
    else:
        with pytest.raises(ImportRefused, match="nothing loaded"):
            list(records)
    text = describe(reader.report, dry_run=True)
    assert f"{bad} refused" in text and "first refused rows: 1, 2, 3" in text
    assert "customer" not in text


def test_a_mapping_mistake_is_named(tmp_path: Path) -> None:
    path = tmp_path / "mapping.toml"
    good = 'source = "x1"\n[logs]\nformat = "csv"\n'
    columns = '[logs.columns]\nts = "a"\nservice = "b"\nlevel = "c"\n'
    for text, problem in (
        (good + columns, "columns: missing message"),
        (good + columns + 'message = "d"\ncolour = "e"\n', "columns: unknown colour"),
        (good + 'timezone = "Mars/Base"\n' + columns + 'message = "d"\n', "unknown time zone"),
        (good + columns + 'message = "d"\n[logs.codes]\nE1 = "NO-0000"\n', "not in the catalog"),
        (good + columns + 'message = "d"\n[logs.services]\nx = "nope"\n', "logs.services.x"),
        ("[logs", "mapping"),
    ):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(MappingError) as caught:
            load_mapping(path)
        assert problem in str(caught.value)


def test_the_example_mapping_fits_the_example_catalog() -> None:
    examples = ROOT / "config" / "examples"
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, pathlib; from rca.importing.mapping import load_mapping;"
            "m = load_mapping(pathlib.Path(sys.argv[1]));"
            "files = (m.logs, m.changes, m.incidents);"
            "print(m.source, all(f.timezone and f.services for f in files))",
            str(examples / "mapping.toml"),
        ],
        env={**os.environ, "RCA_CATALOG": str(examples / "catalog.toml")},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.stdout.strip() == "shop-logs True", done.stderr


# --------------------------------------------------------------------------- runbooks
DOC = """---
doc_id: RB-PAY-01
doc_type: runbook
title: Restart payments
services: [payment-service]
category: DB_POOL_EXHAUSTION
---
## Resolution
Restart it.
"""


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (DOC.replace("RB-PAY-01", "runbook one"), "doc_id must look like"),
        (DOC.replace("doc_type: runbook", "doc_type: learned"), "doc_type must be one of"),
        (DOC.replace("payment-service", "nope"), "not in the catalog"),
        (DOC.replace("DB_POOL_EXHAUSTION", "BAD_LUCK"), "category is not one"),
        (DOC.replace("title: Restart payments\n", ""), "title is missing"),
        (DOC.replace("title: Restart payments", "title: [oops"), "header cannot be read"),
        (DOC.replace("## Resolution\nRestart it.\n", ""), "no ## sections"),
        ("just text", "missing front-matter"),
        (DOC.replace("[payment-service]", "payment-service"), "services must be a list"),
        (DOC.replace("category:", "error_codes: PAY-5041\ncategory:"), "error_codes must be"),
        (DOC.replace("category:", "error_codes: [5041]\ncategory:"), "error_codes must be"),
    ],
)
def test_a_wrong_runbook_stops_the_import(tmp_path: Path, text: str, problem: str) -> None:
    (tmp_path / "good.md").write_text(DOC, encoding="utf-8")
    assert [doc.doc_id for doc in read_documents(tmp_path)] == ["RB-PAY-01"]
    (tmp_path / "bad.md").write_text(text, encoding="utf-8")
    with pytest.raises(ImportRefused) as caught:
        read_documents(tmp_path)
    assert "bad.md" in str(caught.value) and problem in str(caught.value)


def test_an_empty_folder_or_a_repeated_id_changes_nothing(tmp_path: Path) -> None:
    with pytest.raises(ImportRefused, match="no .md files"):
        read_documents(tmp_path)
    for name in ("a.md", "b.md"):
        (tmp_path / name).write_text(DOC, encoding="utf-8")
    with pytest.raises(ImportRefused, match="also the ID of a.md"):
        read_documents(tmp_path)
