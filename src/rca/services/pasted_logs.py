"""Read log or error text an engineer added to an incident, as masked log lines.

Pasted text has no fixed format, so each field is looked for: a time, a level, a system name, an
error code and a trace ID. In a CSV or JSON file they come from its columns. The page shows what
was found before anything is stored.
"""

import hashlib
import hmac
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from rca.privacy.masking import mask_text
from rca.schemas.api import LogField
from rca.services.log_files import LogFormat, read_records, usual_columns
from rca.taxonomy import ERROR_CODES, ServiceId, parse_service

MAX_ENTRIES = 10_000
MAX_ENTRY_CHARS = 20_000  # a longer entry is cut; the analysis reads its first 300 anyway
CUT_MARGIN = 500  # dropped from the end of a cut entry: half an email would not be masked
UNKNOWN_SHOWN = 5  # system names the catalog does not have
HEAD_CHARS = 160  # how far into an entry its level and system are looked for
TIME_WITHIN = 40  # a line starts an entry if its time begins this early
ASSUMED = "[time assumed] "  # in the text, so the model and every reader of the line see it
EARLIEST = datetime(2000, 1, 1, tzinfo=UTC)

LEVELS = {
    "FATAL": "FATAL",
    "CRITICAL": "FATAL",
    "ERROR": "ERROR",
    "ERR": "ERROR",
    "SEVERE": "ERROR",
    "WARN": "WARN",
    "WARNING": "WARN",
    "INFO": "INFO",
    "INFORMATION": "INFO",
    "NOTICE": "INFO",
    "DEBUG": "DEBUG",
    "TRACE": "DEBUG",
}
_NAMES = "|".join(sorted(LEVELS, key=len, reverse=True))
_LEVEL = re.compile(rf"\b({_NAMES})\b")  # upper case only: "error" is also an ordinary word
_NAMED_LEVEL = re.compile(rf"\b(?:level|severity)[\"']?\s*[=:]\s*[\"']?({_NAMES})\b", re.I)
_CODE = re.compile(r"\b[A-Z]{2,6}-\d{4}\b")
_START = re.compile(rf"[\[(<]?(?:(?:{_NAMES})\b|[A-Z]{{2,6}}-\d{{4}}\b)")
_TIME = re.compile(
    r"(?:(?P<iso>\d{4}[-/]\d\d[-/]\d\d)[T ]"
    r"|(?P<day_first>\d{1,2}[/ -][A-Z][a-z]{2}[/ -]\d{4})[: ]"
    r"|(?P<no_year>[A-Z][a-z]{2} +\d{1,2}) )?"
    r"(?<!\d)(?P<clock>\d{1,2}:\d\d:\d\d)(?:[.,](?P<fraction>\d{1,9}))?"
    r"(?: ?(?P<half>[AaPp][Mm])\b)?"
    r" ?(?P<zone>Z\b|UTC\b|GMT\b|[+-]\d\d:?\d\d\b)?"
)
_NAMED_SERVICE = re.compile(
    r"\b(?:service|service_name|app|application|logger)[\"']?\s*[=:]\s*[\"']?([\w.-]+)", re.I
)
_TRACE = re.compile(
    r"\b(?:trace_?id|correlation_?id|request_?id)[\"']?\s*[=:]\s*[\"']?([\w-]{6,})", re.I
)
_FAILED = re.compile(r"error|exception|fail|refused|timed? ?out|traceback|denied|unavailable", re.I)
_COLOUR = re.compile(r"\x1b\[[\d;]*m")  # copied from a terminal


@dataclass
class Entry:
    """One log line read from the text; `message` is masked."""

    ts: datetime
    service: ServiceId
    level: str
    error_code: str | None
    message: str
    correlation_id: str | None
    time_assumed: bool


@dataclass
class Paste:
    """What the text held, in its own order."""

    entries: list[Entry] = field(default_factory=list)
    masked: int = 0  # private values replaced
    text_hash: str = ""  # keyed, so it says nothing about the text
    skipped: int = 0  # rows of a file that could not be read
    names: list[str] = field(default_factory=list)  # a file's columns
    columns: dict[LogField, str] = field(default_factory=dict)  # and those that were used
    unknown_systems: list[str] = field(default_factory=list)  # a few, masked

    @property
    def without_time(self) -> int:
        """How many entries had no usable time."""
        return sum(entry.time_assumed for entry in self.entries)


def read_paste(
    text: str,
    reported_at: datetime,
    service: ServiceId,
    zone: ZoneInfo,
    secret: bytes,
    file_format: LogFormat = "text",
    columns: dict[LogField, str] | None = None,
) -> Paste:
    """The masked entries in `text`; none if it is blank.

    It stops one past MAX_ENTRIES, counting `skipped` rows, so a longer text can be refused.

    `service` is used for entries that name no known system, `zone` for times without one, and
    `reported_at` for a missing date, or for the whole time if there is none. For a CSV or JSON
    file, `columns` says which column holds what; without it the usual names are looked for, and
    a file with no message column gives no entries. Raises UnreadableFile.
    """
    paste = Paste(text_hash=_digest(secret, "paste", text.strip()))
    if file_format != "text":
        _read_file(paste, text, reported_at, service, zone, secret, file_format, columns)
        return paste
    for raw in _entries(_COLOUR.sub("", text))[: MAX_ENTRIES + 1]:
        _add(paste, _from_text(raw, reported_at, zone), reported_at, service, secret)
    return paste


@dataclass
class _Found:
    """What one entry says about itself, before masking."""

    message: str
    ts: datetime | None
    service: ServiceId | None
    level: str | None = None
    code: str | None = None
    trace: str | None = None


def _read_file(
    paste: Paste,
    text: str,
    reported_at: datetime,
    service: ServiceId,
    zone: ZoneInfo,
    secret: bytes,
    file_format: LogFormat,
    columns: dict[LogField, str] | None,
) -> None:
    """Fill `paste` from the records of a CSV or JSON file."""
    records = read_records(text, file_format, MAX_ENTRIES)
    paste.names, paste.skipped = records.names, records.skipped
    paste.columns = usual_columns(records.names) if columns is None else columns
    if "message" not in paste.columns:
        return
    unknown: dict[str, None] = {}
    for row in records.rows:
        cell = {name: row.get(column, "") for name, column in paste.columns.items()}
        if not cell["message"]:
            paste.skipped += 1
            continue
        named = cell.get("service", "")
        known = parse_service(named)
        if named and known is None:
            unknown[named[:60]] = None
        found = _Found(
            message=cell["message"],
            ts=_cell_time(cell.get("time", ""), reported_at, zone),
            service=known,
            level=LEVELS.get(cell.get("level", "").upper()),
            code=cell.get("error_code"),
            trace=cell.get("trace"),
        )
        _add(paste, found, reported_at, service, secret)
    paste.unknown_systems = [mask_text(name, secret)[0] for name in [*unknown][:UNKNOWN_SHOWN]]


def _add(
    paste: Paste, found: _Found, reported_at: datetime, service: ServiceId, secret: bytes
) -> None:
    """Mask one entry, fill in what it does not say, and add it to `paste`."""
    raw = found.message[:MAX_ENTRY_CHARS]
    codes = [found.code or "", *_CODE.findall(raw)]
    code = next((code for code in codes if code in ERROR_CODES), None)
    message, counts = mask_text(raw, secret)
    if len(found.message) > MAX_ENTRY_CHARS:
        message = message[:-CUT_MARGIN] + " (cut here)"
    paste.masked += sum(counts.values())
    paste.entries.append(
        Entry(
            ts=found.ts or reported_at,
            service=found.service or (ERROR_CODES[code].service if code else service),
            level=found.level or _level(raw, code),
            error_code=code,
            message=message if found.ts else ASSUMED + message,
            correlation_id=(
                f"c-{_digest(secret, 'trace', found.trace)[:12]}" if found.trace else None
            ),
            time_assumed=found.ts is None,
        )
    )


def _entries(text: str) -> list[str]:
    """The text cut into entries; a line that starts none belongs to the one above."""
    entries: list[list[str]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if not entries or _starts_entry(line):
            entries.append([])
        entries[-1].append(line.rstrip())
    return ["\n".join(lines) for lines in entries]


def _starts_entry(line: str) -> bool:
    """Whether a line begins with a time, a level or an error code. An indented one never does."""
    if line[0].isspace():
        return False
    return bool(_START.match(line) or _find_time(line))


def _find_time(line: str) -> re.Match[str] | None:
    """The time a line begins with, after a bracket or a short name at most."""
    found = _TIME.search(line[:HEAD_CHARS])
    return found if found and found.start() <= TIME_WITHIN else None


def _from_text(raw: str, reported_at: datetime, zone: ZoneInfo) -> _Found:
    """What an entry of free text says about itself."""
    first_line = raw.partition("\n")[0]
    moment, found = _time(first_line, reported_at, zone)
    if moment is not None and found is not None and not first_line[: found.start()].strip("[( "):
        raw = raw[found.end() :].lstrip("]) ")  # shown in its own column
    trace = _TRACE.search(raw[:MAX_ENTRY_CHARS])
    return _Found(raw, moment, _service(raw), trace=trace[1] if trace else None)


def _time(
    line: str, reported_at: datetime, zone: ZoneInfo
) -> tuple[datetime | None, re.Match[str] | None]:
    """The entry's time in UTC and where it stands; None if there is none that can be trusted."""
    found = _find_time(line)
    if found is None:
        return None, None
    dated = found["iso"] or found["day_first"] or found["no_year"]
    if not dated and re.search(r"\d[/.-]\d+\W*$", line[: found.start()]):
        return None, found  # a date in a form that could be read two ways, such as 03/04/2026
    if found["zone"]:
        mark = found["zone"].replace(":", "")
        offset = "+0000" if mark in ("Z", "UTC", "GMT") else mark
        here = datetime.strptime(offset, "%z").tzinfo
    else:
        here = zone
    near = reported_at.astimezone(here)
    try:
        if found["iso"]:
            days = [found["iso"].replace("/", "-")]
        elif found["day_first"]:
            text = re.sub(r"[/ ]", "-", found["day_first"])
            days = [datetime.strptime(text, "%d-%b-%Y").strftime("%Y-%m-%d")]
        elif found["no_year"]:
            days = _real_days(f"{near.year + shift} {found['no_year']}" for shift in (-1, 0, 1))
        else:
            days = [f"{near + timedelta(days=shift):%Y-%m-%d}" for shift in (-1, 0, 1)]
        clock = found["clock"].zfill(8)
        if half := found["half"]:
            clock = f"{datetime.strptime(f'{clock} {half}', '%I:%M:%S %p'):%H:%M:%S}"
        fraction = (found["fraction"] or "0")[:6]
        moments = [
            datetime.fromisoformat(f"{day}T{clock}.{fraction:0<6}").replace(tzinfo=here)
            for day in days
        ]
    except ValueError:
        return None, found
    if not moments:
        return None, found
    return _plausible(min(moments, key=lambda at: abs(at - reported_at))), found


def _plausible(moment: datetime) -> datetime | None:
    """The time in UTC, or None before 2000 or more than a day ahead."""
    try:
        moment = moment.astimezone(UTC)
    except OverflowError:
        return None
    return moment if EARLIEST <= moment <= datetime.now(UTC) + timedelta(days=1) else None


def _cell_time(cell: str, reported_at: datetime, zone: ZoneInfo) -> datetime | None:
    """The time in a column: as in text, without seconds, or as a number since 1970."""
    try:
        if re.fullmatch(r"\d{9,19}(\.\d+)?", cell):
            seconds = float(cell)
            while seconds > 1e11:  # milli-, micro- or nanoseconds
                seconds /= 1000
            return _plausible(datetime.fromtimestamp(seconds, UTC))
        if re.match(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d", cell):
            moment = datetime.fromisoformat(cell)
            return _plausible(moment if moment.tzinfo else moment.replace(tzinfo=zone))
    except (ValueError, OverflowError, OSError):
        pass  # perhaps a form that only `_time` knows
    return _time(cell, reported_at, zone)[0]


def _real_days(dates: Iterable[str]) -> list[str]:
    """Those of "2026 Dec 24" that exist (29 February does not every year), as ISO dates."""
    days = []
    for text in dates:
        try:
            days.append(datetime.strptime(text, "%Y %b %d").strftime("%Y-%m-%d"))
        except ValueError:
            continue
    return days


def _service(raw: str) -> ServiceId | None:
    """The system that wrote the entry, if the catalog knows it.

    Only a labelled name, or one before the level or right after it: a name further on is
    usually the system the message complains about.
    """
    head = raw.partition("\n")[0][:HEAD_CHARS]
    for name in _NAMED_SERVICE.findall(head):
        if service := parse_service(name):
            return service
    level = _LEVEL.search(head)
    before = re.findall(r"[\w-]+", head[: level.end()]) if level else []
    after = re.findall(r"[\w-]+", head[level.end() if level else 0 :])[:1]
    return next(filter(None, map(parse_service, before + after)), None)


def _level(raw: str, code: str | None) -> str:
    """The entry's level as written, or a guess from its words."""
    head = raw[:HEAD_CHARS]
    if written := _NAMED_LEVEL.search(head) or _LEVEL.search(head):
        return LEVELS[written[1].upper()]
    return "ERROR" if code or _FAILED.search(raw) else "INFO"


def _digest(secret: bytes, *parts: str) -> str:
    """A keyed hash, so an ID or a text is recognised again without being stored."""
    message = "\x1f".join(parts).encode("utf-8", "replace")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()
