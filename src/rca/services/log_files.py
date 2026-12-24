"""Turn the text of a CSV or JSON log file into records, and find which column holds what.

Column names differ from system to system. The usual ones are recognised; for the rest, the page
asks. (`rca-import` reads bigger exports, with a mapping file.)
"""

import csv
import io
import json
import re
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, Literal

from rca.schemas.api import LogField

LogFormat = Literal["text", "csv", "json"]

# In order of preference, as `_plain` writes them: "@timestamp" and "log.level" match too.
USUAL_NAMES: dict[LogField, tuple[str, ...]] = {
    "time": ("timestamp", "time", "ts", "datetime", "date_time", "event_time", "log_time", "date"),
    "level": ("level", "severity", "log_level", "loglevel", "lvl", "severity_text"),
    "service": (
        "service",
        "service_name",
        "app",
        "app_name",
        "application",
        "component",
        "system",
        "source",
        "logger",
    ),
    "message": ("message", "msg", "text", "error_message", "description", "body", "error", "log"),
    "error_code": ("error_code", "errorcode", "code"),
    "trace": ("trace_id", "traceid", "correlation_id", "correlationid", "request_id", "requestid"),
}
MAX_COLUMNS = 200  # names offered for choosing
MAX_DEPTH = 5  # of nested JSON objects


class UnreadableFile(ValueError):
    """The text is not in the format its name says; the message is for the person."""


@dataclass
class Records:
    """A file's records as text cells."""

    rows: list[dict[str, str]] = field(default_factory=list)
    names: list[str] = field(default_factory=list)  # every column, in first-seen order
    skipped: int = 0  # rows that could not be read


def read_records(text: str, file_format: LogFormat, limit: int) -> Records:
    """The records of a CSV or JSON file, at most `limit` + 1 so a longer file can be refused.

    Raises UnreadableFile if it is not such a file.
    """
    text = text.removeprefix("\ufeff").strip()
    return _csv(text, limit) if file_format == "csv" else _json(text, limit)


def usual_columns(names: list[str]) -> dict[LogField, str]:
    """The column for each field whose name is one of the usual ones."""
    by_plain: dict[str, str] = {}
    for name in names:
        by_plain.setdefault(_plain(name), name)
    found = {}
    for wanted, usual in USUAL_NAMES.items():
        matches = [by_plain[plain] for plain in usual if plain in by_plain]
        if matches:
            found[wanted] = matches[0]
    return found


def _plain(name: str) -> str:
    """A column name in lower case with single underscores: "Log.Level" is "log_level"."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _csv(text: str, limit: int) -> Records:
    """Rows of a file whose first line names the columns; comma, semicolon, tab or bar between."""
    header = text.partition("\n")[0]
    delimiter = max(",;\t|", key=header.count)
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
        names = list(dict.fromkeys(name for name in reader.fieldnames or [] if name))
        records = Records(names=names[:MAX_COLUMNS])
        for row in islice(reader, limit + 1):
            # DictReader marks a row with too many or too few cells with None.
            if None in row or None in row.values():
                records.skipped += 1
            else:
                records.rows.append({name: _text(cell) for name, cell in row.items()})
    except csv.Error:
        raise UnreadableFile("this is not a CSV file the app can read") from None
    return records


def _json(text: str, limit: int) -> Records:
    """Records of a JSON list, of an object that holds one, or of one object per line."""
    found: list[Any]
    try:
        whole = json.loads(text)
    except RecursionError:
        raise UnreadableFile("this JSON is nested too deeply") from None
    except ValueError:
        lines = (line for line in text.splitlines() if line.strip())
        found = [_json_line(line) for line in islice(lines, limit + 1)]
    else:
        if isinstance(whole, dict):
            lists = [value for value in whole.values() if isinstance(value, list)]
            inside = next((value for value in lists if value and isinstance(value[0], dict)), None)
            whole = inside or [whole]
        found = whole[: limit + 1] if isinstance(whole, list) else []
    objects = [item for item in found if isinstance(item, dict)]
    if not objects:
        raise UnreadableFile("this is not a JSON file with log records")
    records = Records(skipped=len(found) - len(objects))
    names: dict[str, None] = {}
    for item in objects:
        row = _flat(item)
        records.rows.append(row)
        names |= dict.fromkeys(row)
    records.names = list(names)[:MAX_COLUMNS]
    return records


def _json_line(line: str) -> Any:
    """What one line holds, or None if it is not JSON."""
    try:
        return json.loads(line)
    except (ValueError, RecursionError):
        return None


def _flat(item: dict[str, Any], prefix: str = "", depth: int = 1) -> dict[str, str]:
    """An object's values as text; a nested one's names are joined with dots."""
    row: dict[str, str] = {}
    for name, value in item.items():
        if isinstance(value, dict) and depth < MAX_DEPTH:
            row |= _flat(value, f"{prefix}{name}.", depth + 1)
        else:
            row[f"{prefix}{name}"] = _text(value)
    return row


def _text(value: Any) -> str:
    """A cell as text PostgreSQL can store."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    # JSON can hold NUL and half a character pair, which cannot be stored.
    return text.replace("\x00", "").encode("utf-8", "replace").decode().strip()
