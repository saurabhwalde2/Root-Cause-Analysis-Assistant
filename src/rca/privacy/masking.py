"""PII masking, applied at ingestion and again before every LLM call.

Placeholders are keyed hashes of the value (`<EMAIL_3fa2c1>`), so the same value gets the same
placeholder on every line, in every run, at both layers, and masking twice changes nothing.
Our own identifiers (log:, kb:, chg:, INC-, correlation/span IDs, error codes) are never touched.
"""

import hashlib
import hmac
import re
from collections import Counter
from functools import partial
from typing import Any

from rca.schemas.evidence import REF_ID

PLACEHOLDER = re.compile(r"<[A-Z]+_[0-9a-f]{6}>")

# Spans that must survive masking unchanged.
_PROTECTED = re.compile(
    PLACEHOLDER.pattern  # existing placeholders
    # Evidence refs in exactly the citation format: a looser "log:\w+" also swallowed the
    # user part of an address written right after it ("log:customer.one@example.com").
    + rf"|\b{REF_ID}"
    + r"|\bINC-\d{4,6}\b"
    r"|\b[cs]-[0-9a-f]{8,16}\b"  # correlation / span IDs
    r"|\buser_[0-9a-f]{8}\b"  # pseudonyms
    r"|\b[A-Z]{2,6}-\d{4}\b"  # error codes
)

_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
_G = r"[0-9A-Fa-f]{1,4}"  # one IPv6 group
_IPV6_FULL = rf"(?:{_G}:){{2,7}}{_G}"
# The "::" forms: 2001:db8::1, 2001:db8::, ::1.
_IPV6_SHORT = rf"(?:{_G}:){{1,6}}(?::{_G}){{1,6}}|(?:{_G}:){{1,7}}:|::(?:{_G}:){{0,5}}{_G}"
_LOGIN_KEYS = r"password|passwd|pwd"
_SENSITIVE_KEYS = (
    rf"{_LOGIN_KEYS}|passphrase|(?<=[_-])pass|token|sess(?:ion)?[_-]?id"
    r"|(?:access|account|api|encryption|private|secret|signing)[_-]?key|secret"
)
# What may follow the key word in a name (DB_PASSWORD_PROD, password2), but not a name that
# describes the secret instead of holding it (token_count). Bounded, so long runs stay fast.
_NAME_END = (
    r"(?:\d{1,4}|[_-](?![\w-]{0,30}(?:age|at|count|enabled|expir[a-z]*|file|length|limit|max|min|"
    r"name|path|policy|required|status|ttl|type|url|used|version)(?![A-Za-z]))[\w-]{1,30})?"
)
_SENSITIVE_FIELD = re.compile(
    rf"(?i).*(?:{_SENSITIVE_KEYS}){_NAME_END}|(?:set-)?cookie|(?:proxy-)?authorization"
)
_QUOTE = r"\\{0,3}[\"']"  # a quote, or an escaped one from JSON inside a log message
_BARE = r"(?:[^\s,;\"'\\]|\\(?![\"'])){4,}"
# A quoted value runs to its closing quote; without one, or unquoted, to the next separator.
_VALUE = (
    rf"(?P<quote>{_QUOTE})?(?P<value>(?(quote)"
    rf"(?:(?:(?!(?P=quote))(?:\\.|[^\n])){{1,200}}(?=(?P=quote))|{_BARE})|{_BARE}))"
)
# Words that follow "password:" in ordinary messages, where no password is given.
_PROSE_AFTER_KEY = (
    r"accepted|change|changed|check|empty|expired|expires|failed|failure|incorrect|invalid|locked|"
    r"mismatch|missing|must|none|not|null|please|policy|refused|rejected|required|reset|rotated|"
    r"rotation|same|sent|this|unknown|updated|user|users|when|with|wrong|your"
)
_PEM_GAP = r"(?:\\n|\s)*"  # a line break, or one written as \n in a log message

# Order matters: longer, more specific patterns first. A pattern with a `value` group masks
# only that group, so the key stays readable (password=<SECRET_1a2b3c>).
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # With its END line, or cut short: then only the key text that follows.
    (
        "PRIVKEY",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
            rf"(?:{_PEM_GAP}[A-Za-z0-9+/=]{{16,}})*"
            rf"(?:{_PEM_GAP}(?:[A-Za-z0-9+/=]+{_PEM_GAP})?"
            r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----)?"
        ),
    ),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("TOKEN", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}")),
    # Google, OpenAI and Anthropic style, Stripe style, GitLab, Google OAuth.
    (
        "APIKEY",
        re.compile(
            r"\b(?:AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9_-]{20,}"
            r"|[rs]k_(?:live|test)_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_-]{20,}"
            r"|ya29\.[A-Za-z0-9_-]{20,})"
        ),
    ),
    ("AWSKEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GHTOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_\w{22,})\b")),
    ("SLACK", re.compile(r"\b(?:xox[a-z]|xapp)-[A-Za-z0-9-]{10,}")),
    # user:password in a connection URL, the user or an "@" in the password optional, or a long
    # token alone; before EMAIL, which would take "password@host.tld".
    (
        "URLCRED",
        re.compile(
            r"(?<=://)(?:[^/\s:@]*:[^/\s@]+(?:@[^/\s@\"',]+)*|[^/\s:@]{16,})(?=@)",
        ),
    ),
    # The whole cookie list: any of its names can hold a session.
    (
        "SECRET",
        re.compile(
            rf"(?i)\bcookie(?:{_QUOTE})?\s*[:=]\s*(?:{_QUOTE})?"
            r"(?P<value>[^\s;,\"'=]{1,128}=[^\s;,\"']*"
            r"(?:;\s*[^\s;,\"'=]{1,128}(?:=[^\s;,\"']*)?)*)"
        ),
    ),
    # A scheme and its credentials, or one long value with a digit.
    (
        "SECRET",
        re.compile(
            rf"(?i)\bauthorization(?:{_QUOTE})?\s*[:=]\s*(?:{_QUOTE})?"
            r"(?:(?:basic|bearer|digest|token|apikey)\s+(?=[^\s,;\"']{4})"
            r"|(?=[^\s,;\"']{16})(?=[^\s,;\"'\d]{0,200}\d))"
            r"(?P<value>[^\s,;\"'\\]+)"
        ),
    ),
    # A signature, or a key in a link's query, up to the next parameter.
    (
        "SECRET",
        re.compile(r"(?i)(?:[?&](?:sig|key)|\b(?:x-amz-)?signature)=(?P<value>[^\s&#\"'<>]{8,})"),
    ),
    # key=value and "key": "value" always; "key: value" only when the value holds a digit, so
    # ordinary prose such as "token: expired" is left alone.
    (
        "SECRET",
        re.compile(
            rf"(?i)(?:{_SENSITIVE_KEYS}){_NAME_END}"
            rf"(?:(?:{_QUOTE})?\s*=>?\s*|{_QUOTE}\s*:\s*(?={_QUOTE})"
            rf"|(?:{_QUOTE})? ?:\s*(?=(?:{_QUOTE})?[^\s,;\"'\d]{{0,200}}\d)){_VALUE}"
        ),
    ),
    # A password may hold no digit at all.
    (
        "SECRET",
        re.compile(
            rf"(?i)(?:{_LOGIN_KEYS}|passphrase){_NAME_END}(?:{_QUOTE})? ?:\s*"
            rf"(?!(?:{_QUOTE})?(?:{_PROSE_AFTER_KEY})\b){_VALUE}"
        ),
    ),
    # An XML element: <password>value</password>.
    (
        "SECRET",
        re.compile(
            rf"(?i)<[\w:.-]{{0,40}}?(?:{_SENSITIVE_KEYS}){_NAME_END}>(?P<value>[^<]{{1,200}})(?=</)"
        ),
    ),
    # Command-line options: --db-password value.
    (
        "SECRET",
        re.compile(
            rf"(?i)(?<![\w-])--[\w-]{{0,40}}?(?:{_SENSITIVE_KEYS})\s+"
            rf"(?!-|(?:{_PROSE_AFTER_KEY})\b){_VALUE}"
        ),
    ),
    # Tried only where a run of address characters starts: trying every character of a long run
    # with no "@" takes quadratic time. Punctuation before the address is not part of it.
    (
        "EMAIL",
        re.compile(
            r"(?<![A-Za-z0-9._%+-])[.%+-]*"
            r"(?P<value>[A-Za-z0-9_][A-Za-z0-9._%+-]*@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"
        ),
    ),
    # 13-19 digits in groups of 4ish, starting with a card-network digit; Luhn-checked below.
    ("CARD", re.compile(r"(?<![\d.])[3-6]\d{3}(?:[ -]?\d{3,4}){2,4}(?:[ -]?\d{1,3})?(?![\d.])")),
    # Indian mobile numbers only with a +91 prefix, or after a phone-like key.
    (
        "PHONE",
        re.compile(
            r"\+91[ -]?[6-9]\d{4}[ -]?\d{5}\b"
            r"|(?i:(?<=phone[=: ])|(?<=mobile[=: ])|(?<=tel[=: ]))[6-9]\d{4}[ -]?\d{5}\b"
        ),
    ),
    # US numbers: separators must be there, or any ten digits would match; spaces need the +1.
    (
        "PHONE",
        re.compile(
            r"(?<![\w.-])(?:\+1[ .-]?(?:\([2-9]\d{2}\)|[2-9]\d{2})[ .-]?[2-9]\d{2}[ .-]?\d{4}"
            r"|(?:1[.-])?(?:\([2-9]\d{2}\) ?|[2-9]\d{2}[.-])[2-9]\d{2}[.-]\d{4})(?![\w-])"
        ),
    ),
    ("IPV6", re.compile(rf"(?<![\w:])(?:{_IPV6_SHORT}|{_IPV6_FULL})(?![\w:])")),
    # IPv4: a bare dotted quad is ambiguous with version strings (2.14.0.1), so only private /
    # loopback / link-local ranges are masked unconditionally. See _ip_context_ok.
    ("IP", re.compile(rf"(?<![\w.-]){_OCTET}(?:\.{_OCTET}){{3}}(?![\w.])")),
]

_PRIVATE_V4 = re.compile(r"^(10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)")
_IP_KEY_BEFORE = re.compile(
    r"(?i)(ip|addr|address|client|host|from|peer|remote|src|source|dst|dest|destination|server|"
    r"gateway|via|upstream|resolver)[\s=:\"'(\[]{1,4}$"
)
_VERSION_BEFORE = re.compile(
    r"(?i)\b(v|version|release|build|firmware|upgrad\w*|deploy\w*|patch\w*|roll\w*)\b[^.]{0,40}$"
)
_PORT_OR_RANGE_AFTER = re.compile(r":\d{2,5}\b|/\d{1,2}\b|\s+port\s+\d")


def _ip_context_ok(text: str, start: int, value: str) -> bool:
    """True if a dotted quad is an address, not a version: a private range, after an IP key, or,
    with no word about versions before it, next to a port or range or with a number over 99."""
    if _PRIVATE_V4.match(value):
        return True
    before, after = text[max(0, start - 60) : start], text[start + len(value) :][:12]
    if _IP_KEY_BEFORE.search(before):
        return True
    if _VERSION_BEFORE.search(before):
        return False
    return bool(_PORT_OR_RANGE_AFTER.match(after)) or any(int(n) > 99 for n in value.split("."))


def _passes_luhn(digits: str) -> bool:
    """The checksum every real card number satisfies."""
    total = 0
    for position, char in enumerate(reversed(digits)):
        digit = int(char)
        if position % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _looks_like_card(value: str) -> bool:
    """True for a card-length digit run that passes the Luhn check."""
    digits = re.sub(r"\D", "", value)
    if digits == value:  # one unbroken run: must be a real card length (not epoch millis)
        right_length = len(digits) in (15, 16)
    else:
        right_length = 13 <= len(digits) <= 19
    return right_length and _passes_luhn(digits)


def _placeholder(label: str, value: str, secret: bytes) -> str:
    """The keyed-hash placeholder for `value`, e.g. `<EMAIL_3fa2c1>`."""
    digest = hmac.new(secret, f"{label}:{value}".encode(), hashlib.sha256).hexdigest()
    return f"<{label}_{digest[:6]}>"


def _protected_spans(text: str) -> list[tuple[int, int]]:
    """Where our own IDs and existing placeholders sit in `text`."""
    return [match.span() for match in _PROTECTED.finditer(text)]


def _overlaps(span: tuple[int, int], protected: list[tuple[int, int]]) -> bool:
    """True if `span` touches any protected span."""
    start, end = span
    return any(start < p_end and p_start < end for p_start, p_end in protected)


def mask_text(text: str, secret: bytes) -> tuple[str, Counter[str]]:
    """Return `text` with PII replaced by keyed-hash placeholders, and counts per label."""
    counts: Counter[str] = Counter()
    for label, pattern in PATTERNS:
        if pattern.search(text) is None:  # most lines hold no PII: skip the expensive work
            continue
        replace = partial(
            _replacement,
            label=label,
            source=text,
            protected=_protected_spans(text),
            secret=secret,
            counts=counts,
        )
        text = pattern.sub(replace, text)
    return text, counts


def _replacement(
    match: re.Match[str],
    *,
    label: str,
    source: str,
    protected: list[tuple[int, int]],
    secret: bytes,
    counts: Counter[str],
) -> str:
    """What one pattern match becomes: a placeholder, or the original text if it isn't PII."""
    value = match.group()
    if label in ("SECRET", "URLCRED"):
        # A password can look like one of our IDs (WINTER-2024), so only placeholders are kept.
        hidden = match.group("value") if "value" in match.re.groupindex else value
        if not re.search(r"\w", PLACEHOLDER.sub("", hidden)):
            return value
    elif _overlaps(match.span(), protected):
        return value
    if label == "CARD":
        if not _looks_like_card(value):
            return value
        value = re.sub(r"\D", "", value)
    if label == "IP" and not _ip_context_ok(source, match.start(), value):
        return value
    counts[label] += 1
    if "value" in match.re.groupindex:
        key = value[: match.start("value") - match.start()]
        return key + _placeholder(label, match.group("value"), secret)
    return _placeholder(label, value.strip(), secret)


def _mask_field(key: str, text: str, secret: bytes) -> tuple[str, Counter[str]]:
    """Mask a string stored under `key`, whose name can say what the value is (source_ip)."""
    if _SENSITIVE_FIELD.fullmatch(key):
        if not text or PLACEHOLDER.fullmatch(text):
            return text, Counter()
        return _placeholder("SECRET", text, secret), Counter(SECRET=1)
    prefix = f"{key}="
    masked, counts = mask_text(prefix + text, secret)
    if not masked.startswith(prefix):  # the key itself was masked: mask the value alone
        return mask_text(text, secret)
    return masked.removeprefix(prefix), counts


def mask_json(value: Any, secret: bytes, key: str = "") -> tuple[Any, Counter[str]]:
    """Mask every string inside a JSON-like structure; `user_id` values become pseudonyms.

    `key` is the field the value sits under, which also covers the strings of a list.
    """
    counts: Counter[str] = Counter()
    if isinstance(value, str):
        return _mask_field(key, value, secret) if key else mask_text(value, secret)
    if isinstance(value, dict):
        masked_dict = {}
        for name, item in value.items():
            if name == "user_id" and isinstance(item, str):
                masked_dict[name] = pseudonymize_user(item, secret)
                continue
            masked_dict[name], item_counts = mask_json(item, secret, name)
            counts += item_counts
        return masked_dict, counts
    if isinstance(value, list):
        masked_list = []
        for item in value:
            masked_item, item_counts = mask_json(item, secret, key)
            masked_list.append(masked_item)
            counts += item_counts
        return masked_list, counts
    return value, counts


def pseudonymize_user(user_id: str, secret: bytes) -> str:
    """Return a stable pseudonym (`user_` + 8 hex) for a user ID."""
    if re.fullmatch(r"user_[0-9a-f]{8}", user_id):
        return user_id
    return "user_" + hmac.new(secret, user_id.encode(), hashlib.sha256).hexdigest()[:8]
