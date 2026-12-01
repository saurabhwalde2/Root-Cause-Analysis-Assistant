"""Words and numbers as the page shows them: times, category names, references in plain words.

Nothing here renders anything. `label_safe` is for the places Streamlit reads Markdown
(captions, expander labels, warning and error boxes): values from logs, documents or the model
are escaped there so they show as typed. Everywhere else untrusted text goes through st.text,
st.code or tables.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from rca.taxonomy import ServiceId

IST = ZoneInfo("Asia/Kolkata")
SERVICE_IDS = {service.value for service in ServiceId}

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
    "AUTH_KEY_MISMATCH": "Login tokens signed with an unknown key",
    "DB_MIGRATION_LOCK": "A database migration is holding a lock",
    "UNKNOWN": "Cause not found in the knowledge base",
}
PATTERN_NAMES = {
    "single": "a single failing service",
    "cascading": "a failure spreading up the call chain",
    "multiple_independent": "more than one independent failure",
    "unclear": "no clear pattern",
}
_MARKDOWN = re.compile(r"([\\`*_{}\[\]()#+\-.!|~<>])")


def label_safe(text: object) -> str:
    """`text` with Markdown characters escaped, for labels Streamlit reads as Markdown."""
    return _MARKDOWN.sub(r"\\\1", str(text))


def _moment(value: str | None) -> datetime | None:
    """An ISO timestamp from the API, in India time."""
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(IST)


def ist(value: str | None) -> str:
    """A full date and time in India time, e.g. "01 Nov 2026, 16:29:34 IST"."""
    moment = _moment(value)
    return moment.strftime("%d %b %Y, %H:%M:%S IST") if moment else ""


def clock(value: str | None) -> str:
    """Just the time of day in India time, for timelines inside one incident."""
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


REF_IN_TEXT = re.compile(r"\[?((?:kb:[A-Z]+-[\w-]+#c\d+|log:\d+|chg:CHG-\d+)(?:,\s*)?)+\]?")
_ONE_REF = re.compile(r"kb:[A-Z]+-[\w-]+#c\d+|log:\d+|chg:CHG-\d+")


def split_refs(sentence: str) -> tuple[str, list[str]]:
    """A sentence without its bracketed reference IDs, and those IDs in order."""
    refs = _ONE_REF.findall(sentence)
    text = REF_IN_TEXT.sub("", sentence).strip()
    return re.sub(r"\s+([.,;])", r"\1", text), list(dict.fromkeys(refs))
