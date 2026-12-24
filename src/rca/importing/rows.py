"""Turn exported rows into masked records, and count what was refused and why.

Nothing here prints or returns a raw row: problems are reported by row number and reason.
"""

import csv
import hashlib
import hmac
import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args
from zoneinfo import ZoneInfo

from rca.importing.mapping import (
    ChangeExport,
    ChangeType,
    Export,
    IncidentExport,
    Level,
    LogExport,
    MappingError,
)
from rca.privacy.masking import mask_json, mask_text
from rca.taxonomy import ERROR_CODES, ServiceId, Severity, parse_service

EARLIEST = datetime(2000, 1, 1, tzinfo=UTC)
CODE = re.compile(r"[A-Z]{2,6}-\d{4}")
CHANGE_ID = re.compile(r"CHG-\d{1,15}")
FAILURE_LEVELS = ("WARN", "ERROR", "FATAL")
EMPTY = {"", "-", "null", "none", "nil", "n/a"}
EXAMPLES = 10  # refused rows listed by number
csv.field_size_limit(10_000_000)  # a long stack trace passes the default of 131,072


class RowError(ValueError):
    """One row cannot be used; the message is the reason and holds no row text."""


@dataclass
class Report:
    """What one file held and what happened to it."""

    kind: str
    read: int = 0
    loaded: int = 0  # new rows; in a dry run, the rows that would be new
    known: int = 0  # stored by an earlier import, or twice in this file
    refused: Counter[str] = field(default_factory=Counter)
    refused_rows: list[int] = field(default_factory=list)
    notes: Counter[str] = field(default_factory=Counter)
    unknown_services: Counter[str] = field(default_factory=Counter)
    masked: Counter[str] = field(default_factory=Counter)
    # Log lines only: what the analysis can work with.
    usable: Counter[str] = field(default_factory=Counter)
    first: datetime | None = None
    last: datetime | None = None

    def refuse(self, number: int, reason: str) -> None:
        """Count one refused row."""
        self.refused[reason] += 1
        if len(self.refused_rows) < EXAMPLES:
            self.refused_rows.append(number)

    def count_line(
        self, moment: datetime, level: str, code: str | None, trace: str | None, latency: int | None
    ) -> None:
        """Count one accepted log line towards the data quality summary."""
        self.first = min(self.first or moment, moment)
        self.last = max(self.last or moment, moment)
        self.usable["lines"] += 1
        self.usable["latency"] += latency is not None
        if level in ("ERROR", "FATAL"):
            self.usable["errors"] += 1
            self.usable["traced"] += trace is not None
            self.usable["coded"] += code is not None


def read_rows(path: Path, export: Export) -> Iterator[tuple[int, dict[str, Any] | None]]:
    """Yield (row number, row) for each record; the row is None if it cannot be read.

    Raises MappingError if the file is not in the mapped format or lacks a mapped column.
    """
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as file:
        if export.format == "csv":
            reader = csv.DictReader(file, delimiter=export.delimiter)
            if missing := set(export.columns.values()) - set(reader.fieldnames or []):
                raise MappingError(f"{path.name}: no column named {', '.join(sorted(missing))}")
            for number, row in enumerate(reader, 1):
                # DictReader marks a row with too many or too few cells with None.
                yield number, None if None in row or None in row.values() else row
        elif export.format == "jsonl":
            for number, line in enumerate(file, 1):
                if line.strip():
                    yield number, _json_object(line)
        else:
            try:
                records = json.load(file)
            except (ValueError, RecursionError):
                raise MappingError(f"{path.name}: not valid JSON") from None
            if not isinstance(records, list):
                raise MappingError(f"{path.name}: expected a JSON list of records")
            for number, record in enumerate(records, 1):
                yield number, record if isinstance(record, dict) else None


def _json_object(line: str) -> dict[str, Any] | None:
    """The JSON object on one line, or None."""
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


class RowReader:
    """Reads one export's fields by their mapped names and masks what it returns."""

    def __init__(self, export: Export, source: str, secret: bytes, report: Report) -> None:
        """Read rows of `export`, from the system `source`, counting into `report`."""
        self.export = export
        self.source = source
        self.secret = secret
        self.report = report
        self.zone = ZoneInfo(export.timezone) if export.timezone else None
        self._seen: Counter[str] = Counter()

    # ------------------------------------------------------------------ plain values
    def value(self, row: dict[str, Any], name: str) -> Any:
        """The raw value of a mapped field. A dotted column reaches into nested JSON."""
        column = self.export.columns.get(name)
        if column is None or column in row:
            return row.get(column)
        found: Any = row
        for part in column.split("."):
            if not isinstance(found, dict):
                return None
            found = found.get(part)
        return found

    def text(self, row: dict[str, Any], name: str) -> str | None:
        """A field as text PostgreSQL can store; None if it is missing or a blank marker."""
        value = self.value(row, name)
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        text = "" if value is None else str(value).replace("\x00", "").strip()
        text = text.encode("utf-8", "replace").decode()  # JSON can hold half a character pair
        return None if text.lower() in EMPTY else text

    def required(self, row: dict[str, Any], name: str) -> str:
        """A field that must be there."""
        text = self.text(row, name)
        if text is None:
            raise RowError(f"{name} is missing")
        return text

    def number(self, row: dict[str, Any], name: str, low: int, high: int) -> int | None:
        """A whole number from `low` to `high`; anything else is left out and noted."""
        text = self.text(row, name)
        if text is None:
            return None
        try:
            number = round(float(text))
        except (ValueError, OverflowError):
            number = low - 1
        if low <= number <= high:
            return number
        self.report.notes[f"{name} is not a usable number and was left out"] += 1
        return None

    def time(self, row: dict[str, Any], name: str) -> datetime:
        """A time with its zone. Numbers are read as seconds, or smaller units, since 1970."""
        text = self.required(row, name)
        try:
            if self.export.time_format:
                moment = datetime.strptime(text, self.export.time_format)
            elif re.fullmatch(r"\d{9,19}(\.\d+)?", text):
                seconds = float(text)
                while seconds > 1e11:  # milli-, micro- or nanoseconds
                    seconds /= 1000
                moment = datetime.fromtimestamp(seconds, UTC)
            else:
                moment = datetime.fromisoformat(text)
        except (ValueError, OverflowError, OSError):
            raise RowError(f"{name} is not a time this mapping can read") from None
        if moment.tzinfo is None:
            if self.zone is None:
                raise RowError(f"{name} has no time zone and the mapping gives none")
            moment = moment.replace(tzinfo=self.zone)
        if not EARLIEST <= moment <= datetime.now(UTC) + timedelta(days=1):
            raise RowError(f"{name} is before 2000 or in the future")
        return moment.astimezone(UTC)

    def service(self, name: str) -> ServiceId | None:
        """The catalog service for an exported name; an unknown one is counted."""
        service = self.export.services.get(name) or parse_service(name)
        if service is None:
            self.report.unknown_services[mask_text(name, self.secret)[0][:60]] += 1
        return service

    # ------------------------------------------------------------------ masked values
    def masked(self, text: str) -> str:
        """`text` with private values replaced, counted in the report."""
        clean, counts = mask_text(text, self.secret)
        self.report.masked.update(counts)
        return clean

    def digest(self, *parts: str) -> str:
        """A keyed hash of `parts`, so IDs from the export are never stored as they were."""
        message = "\x1f".join((self.source, *parts)).encode("utf-8", "replace")
        return hmac.new(self.secret, message, hashlib.sha256).hexdigest()

    def source_key(self, row: dict[str, Any]) -> str:
        """The key that tells a repeated line: its event ID, or its content and occurrence."""
        event_id = self.text(row, "event_id")
        if event_id:
            return self.digest("event", event_id)
        content = self.digest("row", json.dumps(row, sort_keys=True, default=str))
        self._seen[content] += 1
        return f"{content}-{self._seen[content]}"

    def short_id(self, row: dict[str, Any], name: str, prefix: str, length: int) -> str | None:
        """An ID in this app's form (c-… or s-…), the same for every line that shares it."""
        text = self.text(row, name)
        if text is None or set(text) <= {"0", "-"}:  # tracing libraries send zeros for "none"
            return None
        return f"{prefix}-{self.digest(name, text)[:length]}"


def log_record(reader: RowReader, row: dict[str, Any]) -> tuple:
    """One masked log line, in the column order load.py copies; raises RowError."""
    export: LogExport = reader.export
    moment = reader.time(row, "ts")
    service = reader.service(reader.required(row, "service"))
    if service is None:
        raise RowError("service is not in the catalog")
    raw_level = reader.required(row, "level")
    level = export.levels.get(raw_level, raw_level.upper())
    if level not in get_args(Level):
        raise RowError("level is not one of ours and the mapping does not translate it")
    message = reader.required(row, "message")
    code, attrs = _error_code(reader, row, service, level, message)
    host = reader.text(row, "host")
    if host:
        host, counts = mask_json(host, reader.secret, "host")
        reader.report.masked.update(counts)
    trace = reader.short_id(row, "correlation_id", "c", 12)
    latency = reader.number(row, "latency_ms", 0, 2_147_483_647)
    reader.report.count_line(moment, level, code, trace, latency)
    return (
        reader.source_key(row),
        moment,
        service.value,
        host,
        level,
        code,
        reader.masked(message),
        trace,
        reader.short_id(row, "span_id", "s", 8),
        reader.number(row, "http_status", 100, 599),
        latency,
        json.dumps(attrs),
    )


def _error_code(
    reader: RowReader, row: dict[str, Any], service: ServiceId, level: str, message: str
) -> tuple[str | None, dict[str, str]]:
    """The line's error code, its own or the first matching rule's, and extra attrs."""
    export: LogExport = reader.export
    raw = reader.text(row, "error_code")
    attrs: dict[str, str] = {}
    if raw:
        code = export.codes.get(raw, raw)
        if CODE.fullmatch(code):
            if code not in ERROR_CODES:
                reader.report.notes["error code is not in the catalog (kept)"] += 1
            return code, attrs
        attrs["source_code"] = reader.masked(raw)
    if level in FAILURE_LEVELS:
        lowered = message.lower()
        for rule in export.code_rules:
            if rule.service in (None, service) and rule.contains.lower() in lowered:
                return rule.code, attrs
        reader.report.notes["warning or error line has no error code"] += 1
    return None, attrs


def change_record(reader: RowReader, row: dict[str, Any]) -> dict[str, Any]:
    """One masked change event, with the ID to use if its own is taken; raises RowError."""
    export: ChangeExport = reader.export
    service = reader.service(reader.required(row, "service"))
    if service is None:
        raise RowError("service is not in the catalog")
    raw_type = reader.required(row, "type")
    change_type = export.types.get(raw_type, raw_type.lower())
    if change_type not in get_args(ChangeType):
        raise RowError("type is not one of ours and the mapping does not translate it")
    external_id = reader.required(row, "id")
    # Reports cite changes as CHG- and digits, so any other ID becomes a fixed number. So does
    # one that another system already uses (load.py).
    numbered_id = f"CHG-{int(reader.digest('change', external_id), 16) % 10**12:012d}"
    details = {"external_id": reader.masked(external_id), "source": reader.source}
    if notes := reader.text(row, "notes"):
        details["notes"] = reader.masked(notes)[:1000]
    version = reader.text(row, "version")
    return {
        "change_id": external_id if CHANGE_ID.fullmatch(external_id) else numbered_id,
        "numbered_id": numbered_id,
        "ts": reader.time(row, "ts"),
        "service": service.value,
        "type": change_type,
        "version": reader.masked(version)[:100] if version else None,
        "details": details,
    }


def incident_record(reader: RowReader, row: dict[str, Any]) -> dict[str, Any]:
    """One masked ticket, without its INC- number; raises RowError."""
    export: IncidentExport = reader.export
    raw_severity = reader.required(row, "severity")
    severity = export.severities.get(raw_severity, raw_severity.upper())
    if severity not in list(Severity):
        raise RowError("severity is not one of ours and the mapping does not translate it")
    named = reader.value(row, "services") or []
    if isinstance(named, str):
        named = re.split(r"[,;|]", named)
    if not isinstance(named, list):
        raise RowError("services is not a list")
    services = [reader.service(str(name).strip()) for name in named if str(name).strip()]
    texts = {}
    for name, limit in (("title", 200), ("symptom", 2000)):
        texts[name] = reader.masked(reader.required(row, name))
        if len(texts[name]) > limit:
            texts[name] = texts[name][:limit]
            reader.report.notes[f"{name} was cut to {limit} characters"] += 1
    return {
        "external_ref": f"{reader.source}:{reader.masked(reader.required(row, 'id'))}",
        "reported_at": reader.time(row, "reported_at"),
        "severity": str(severity),
        "services": list(dict.fromkeys(s.value for s in services if s is not None))[:10],
        **texts,
    }
