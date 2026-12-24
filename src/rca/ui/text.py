"""Words and numbers as the page shows them: times, category names, references in plain words.

Nothing here renders anything. `label_safe` is for the places Streamlit reads Markdown
(captions, expander labels, warning and error boxes): values from logs, documents or the model
are escaped there so they show as typed. Everywhere else untrusted text goes through st.text,
st.code or tables.
"""

import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from rca.config import get_settings
from rca.taxonomy import UNLISTED, ServiceId


def zone_label(zone: ZoneInfo) -> str:
    """A short name for column headings: "IST", or "Europe/London" where it varies in the year."""
    names = {datetime(2026, month, 1, tzinfo=zone).tzname() for month in (1, 7)}
    return names.pop() if len(names) == 1 else zone.key


ZONE = ZoneInfo(get_settings().display_timezone)
ZONE_LABEL = zone_label(ZONE)
SEVERITY_NAMES = {"SEV1": "Critical", "SEV2": "High", "SEV3": "Medium", "SEV4": "Low"}
DEFAULT_USER = "Unnamed user"
API_DEFAULT_USER = "local-user"  # what the API stores when a client sends no name
SERVICE_IDS = {service.value for service in ServiceId}
HIGH_CONFIDENCE = 0.9
NOT_LISTED = "Not listed / other"

CATEGORY_NAMES = {
    "DB_POOL_EXHAUSTION": "Database connection pool exhausted",
    "CACHE_TIMEOUT": "Cache too slow to answer",
    "TLS_CERT_EXPIRED": "Expired TLS certificate",
    "BAD_CONFIG_DEPLOY": "Bad configuration in a release",
    "THIRD_PARTY_TIMEOUT": "An outside provider is too slow",
    "MQ_CONSUMER_LAG": "Message consumers falling behind",
    "DISK_FULL": "A disk is full",
    "MEMORY_LEAK_OOM": "Memory leak, containers killed for memory",
    "DNS_FAILURE": "Host names not resolving",
    "UPSTREAM_RATE_LIMIT": "Rate-limited by a provider",
    "AUTH_KEY_MISMATCH": "A key or secret does not match",
    "DB_MIGRATION_LOCK": "A database migration is holding a lock",
    "ADDRESS_POOL_EXHAUSTED": "No free network addresses or ports left",
    "CREDENTIAL_ATTACK": "Password attack locking out accounts",
    "UNKNOWN": "Cause not found in the knowledge base",
}
PATTERN_NAMES = {
    "single": "a single failing service",
    "cascading": "a failure spreading up the call chain",
    "multiple_independent": "more than one independent failure",
    "unclear": "no clear pattern",
}
_MARKDOWN = re.compile(r"([\\`*_{}\[\]()#+\-.!|~<>$])")
INCIDENT_STATUS_LABELS = {
    "open": "Not fixed yet",
    "in_progress": "Being worked on",
    "resolved": "Fixed",
}
# Read a reviewer's comment for a status it states. Only used to offer a change the person then
# confirms with a click; a status never changes from comment text alone. Negations come first,
# so "not resolved yet" and "it isn't fixed" read as open, not resolved.
_NOT = r"(?:not|never|cannot|\w+n['’]t|isnt|wasnt|hasnt|cant)"
_BETWEEN = r"(?:(?:yet|been|be|get|fully|completely|really|actually|properly)\s+){0,3}"
_SAYS_OPEN = re.compile(
    rf"\b(unresolved|{_NOT}\s+{_BETWEEN}(?:resolved?|fix(?:ed)?|recover(?:ed)?|back\s+to\s+normal)|"
    r"still\s+(?:broken|failing|down|open)|reopen\w*)\b",
    re.IGNORECASE,
)
_SAYS_IN_PROGRESS = re.compile(
    r"\b(in\s+progress|investigating|working\s+on\s+it|mitigating)\b", re.IGNORECASE
)
_SAYS_RESOLVED = re.compile(r"\b(resolved|fixed|recovered|back\s+to\s+normal)\b", re.IGNORECASE)


def severity_name(code: str) -> str:
    """A severity as every screen writes it, e.g. "High (SEV2)"."""
    return f"{SEVERITY_NAMES[code]} ({code})" if code in SEVERITY_NAMES else code


def person(name: str) -> str:
    """Who saved something, as shown: the name they typed, or that they gave none."""
    return DEFAULT_USER if name == API_DEFAULT_USER else name


# Masked values as the logs hold them, <IP_56e7f8>. The model sometimes copies only the code, so
# a bare code is read too, but only one that is really in this run. Not after ":" (log:123456).
_MASKED = re.compile(r"<([A-Z]+)_([0-9a-f]{6})>|(?<![\w:-])(?:([A-Z]+)_)?([0-9a-f]{6})(?![\w-])")
_HIDDEN_WORDS = {
    "IP": "IP address",
    "EMAIL": "email",
    "CARD": "card number",
    "PHONE": "phone number",
    "USER": "user name",
}


def system_name(service: str) -> str:
    """A system's name for the page: its ID, or plain words for one the catalog lacks."""
    return NOT_LISTED if service == UNLISTED else service


def readable(run: dict) -> dict:
    """A copy of a run or an incident to show: masking codes read "[hidden email 3fa2c1]"."""
    kinds = {code: kind for kind, code in re.findall(r"<([A-Z]+)_([0-9a-f]{6})>", str(run))}

    def words(match: re.Match[str]) -> str:
        """One masked value in plain words; any other six characters stay as they are."""
        code = match[2] or match[4]
        if code not in kinds:
            return match[0]
        kind = kinds[code]
        return f"[hidden {_HIDDEN_WORDS.get(kind, 'value')} {code}]"

    def walk(value: object) -> object:
        """`value` with every text inside it rewritten; dictionary keys are IDs and stay."""
        if isinstance(value, str):
            return _MASKED.sub(words, value)
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    return walk(run)


def label_safe(text: object) -> str:
    """`text` with Markdown characters escaped, for labels Streamlit reads as Markdown."""
    return _MARKDOWN.sub(r"\\\1", str(text))


def agreed_diagnosis(run: dict) -> tuple[str, str | None, bool]:
    """The cause and starting service people agreed on, and whether a reviewer corrected them.

    The latest review decides, as on the dashboard: a correction replaces what it names, and a
    later "looks right" puts the report's own answer back.
    """
    report = run.get("report") or {}
    category = report.get("root_cause_category", "UNKNOWN")
    origin = report.get("origin_service")
    latest = (run.get("reviews") or [{}])[-1]
    if latest.get("decision") != "corrected":
        return category, origin, False
    return (
        latest.get("corrected_category") or category,
        latest.get("corrected_origin") or origin,
        True,
    )


def suggested_status(comment: str | None) -> str | None:
    """The incident status a comment states (open, in_progress or resolved), or None."""
    if not comment:
        return None
    for status, pattern in (
        ("open", _SAYS_OPEN),
        ("in_progress", _SAYS_IN_PROGRESS),
        ("resolved", _SAYS_RESOLVED),
    ):
        if pattern.search(comment):
            return status
    return None


def _moment(value: str | None) -> datetime | None:
    """An ISO timestamp from the API, in the display time zone."""
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(ZONE)


def local_time(value: str | None) -> str:
    """A full date and time in the display time zone, e.g. "01 Nov 2026, 16:29:34 IST"."""
    moment = _moment(value)
    return moment.strftime("%d %b %Y, %H:%M:%S %Z") if moment else ""


def short_time(value: str | None) -> str:
    """The same time for reading: "4 Nov, 20:22", with the year only if it is not this one."""
    moment = _moment(value)
    if not moment:
        return ""
    year = "" if moment.year == datetime.now(ZONE).year else f" {moment.year}"
    return f"{moment.day} {moment:%b}{year}, {moment:%H:%M}"


def with_utc(value: str) -> str:
    """`local_time` with the UTC time after it, which tickets and logs often use."""
    utc = _moment(value).astimezone(UTC)
    return f"{local_time(value)} ({utc:%d %b, %H:%M} UTC)"


def clock(value: str | None) -> str:
    """Just the time of day in the display time zone, for timelines inside one incident."""
    moment = _moment(value)
    return moment.strftime("%H:%M:%S") if moment else ""


def plural(count: int, word: str, many: str | None = None) -> str:
    """ "1 line", "3 lines"; `many` for irregular plurals."""
    return f"{count:,} {word if count == 1 else many or word + 's'}"


def sentence_start(text: str) -> str:
    """`text` with a capital first letter, unless it starts with a service ID (lower case)."""
    first_word = re.split(r"[\s,]", text, maxsplit=1)[0]
    if first_word in SERVICE_IDS:
        return text
    return text[:1].upper() + text[1:]


def confidence_level(score: float, review_threshold: float) -> str:
    """The confidence in one word; Low is what the API sends to a person.

    A percentage would promise a precision the score does not have: it is the model's opinion of
    itself, held down by a few fixed limits (EVALUATION.md has the accuracy of each level).
    """
    if score < review_threshold:
        return "Low"
    return "High" if score >= HIGH_CONFIDENCE else "Medium"


# Review reasons as the workflow words them (orchestration/routing.py), and in plain words.
_REASONS = [
    (
        re.compile(r"^confidence ([\d.]+) < ([\d.]+)$"),
        lambda m: "the assistant is not sure enough of its answer",
    ),
    (re.compile(r"^root cause unknown$"), lambda m: "the cause is not known"),
    (
        re.compile(r"^verifier: needs human$"),
        lambda m: "the fact check found something the evidence does not back up",
    ),
    (
        re.compile(r"^fact check did not run$"),
        lambda m: "the AI's answer was not fact-checked",
    ),
    (
        re.compile(r"^starting service differs: report says (\S+), logs point to (\S+)$"),
        lambda m: f"the report says it started in {m[1]}, but the logs point to {m[2]}",
    ),
    (
        re.compile(r"^backup AI provider worked on this report$"),
        lambda m: "a backup AI service helped write it, because the usual one did not answer",
    ),
    (re.compile(r"^SEV1 incident$"), lambda m: "this is a critical (SEV1) incident"),
    (
        re.compile(r"^busy window: .*$"),
        lambda m: "there were too many log lines to read them all",
    ),
    (
        re.compile(r"^errors already present at the start of the logs: .*$"),
        lambda m: (
            "the errors were already there in the earliest logs it read, so the problem may have "
            "started earlier"
        ),
    ),
    (
        re.compile(r"^failure pattern is .*: no single origin$"),
        lambda m: "several systems failed together, so it is unclear where it started",
    ),
    (
        re.compile(r"^a change shortly before onset on ([\w-]+), which also failed: .*$"),
        lambda m: f"{m[1]} was changed shortly before the problem, and it failed too",
    ),
    (
        re.compile(r"^errors outside the failure chain: (\S+) on ([\w-]+)$"),
        lambda m: f"{m[2]} had its own errors ({m[1]}) that this cause does not explain",
    ),
    (
        re.compile(r"^pasted lines without a time: .*$"),
        lambda m: "some pasted lines had no time, so it is unclear which failure came first",
    ),
    (
        re.compile(r"^added lines from outside the analysis window: .*$"),
        lambda m: (
            "some added log lines are not from around the time of the report, so check "
            "that they belong to this incident"
        ),
    ),
    (re.compile(r"^no report$"), lambda m: "the assistant could not write a report"),
]


def plain_reason(reason: str) -> str:
    """A review reason in plain words; one this module does not know is returned as it is."""
    for pattern, words in _REASONS:
        match = pattern.match(reason.strip())
        if match:
            return words(match)
    return reason


def category_name(category: str | None) -> str:
    """The category in plain words."""
    return CATEGORY_NAMES.get(category or "UNKNOWN", category or "Unknown")


def reference(ref: str, references: dict[str, dict]) -> str:
    """One reference ID in plain words, e.g. 'Known issue KI-001 "401 spike…", Resolution'."""
    info = references.get(ref)
    if info is None:
        return ref
    if info["kind"] == "document":
        section = f", {info['section']} section" if info.get("section") else ""
        return f"{info['doc_type']} {info['doc_id']} “{info['title']}”{section}"
    if info["kind"] == "log":
        code = f" {info['code']}" if info.get("code") else ""
        message = info.get("message") or ""
        excerpt = message if len(message) <= 90 else message[:89] + "…"
        return (
            f"Log line {ref.removeprefix('log:')}, {info['service']} at {clock(info['ts'])}:"
            f"{code} {excerpt}"
        )
    if info["kind"] == "change":
        return (
            f"Change {info['change_id']}: {info['change_type'].replace('_', ' ')} on "
            f"{info['service']} at {clock(info['ts'])}"
        )
    return ref


_REFS = r"(?:(?:kb:[A-Z]+-[\w-]+#c\d+|log:\d+|chg:CHG-\d+)(?:,\s*)?)+"
REF_IN_TEXT = re.compile(rf"\({_REFS}\)|\[?{_REFS}\]?")  # models cite in either
_ONE_REF = re.compile(r"kb:[A-Z]+-[\w-]+#c\d+|log:\d+|chg:CHG-\d+")


def split_refs(sentence: str) -> tuple[str, list[str]]:
    """A sentence without its bracketed reference IDs, and those IDs in order."""
    refs = _ONE_REF.findall(sentence)
    text = REF_IN_TEXT.sub("", sentence).strip()
    text = re.sub(r"\s+([.,;)])", r"\1", text)
    return re.sub(r" {2,}", " ", text), list(dict.fromkeys(refs))
