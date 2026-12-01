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
    # user part of an address written right after it ("log:alice@corp.com").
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
_SENSITIVE_KEYS = r"password|passwd|pwd|client_secret|secret|access_token|token|api_?key"

# Order matters: longer, more specific patterns first. A pattern with a `value` group masks
# only that group, so the key stays readable (password=<SECRET_1a2b3c>).
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("TOKEN", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}")),
    ("APIKEY", re.compile(r"\b(?:AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9-]{20,})")),
    ("AWSKEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GHTOKEN", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    # user:password in a connection URL; before EMAIL, which would take "password@host.tld".
    ("URLCRED", re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)")),
    # key=value always; "key: value" only when the value holds a digit, so ordinary prose such
    # as "token: expired" is left alone.
    (
        "SECRET",
        re.compile(
            rf"(?i)\b(?:{_SENSITIVE_KEYS})(?:\s*=\s*|:\s*(?=[^\s,;\"']*\d))"
            r"(?P<value>[^\s,;\"']{4,})"
        ),
    ),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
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
    ("IPV6", re.compile(rf"(?<![\w:])(?:{_IPV6_SHORT}|{_IPV6_FULL})(?![\w:])")),
    # IPv4: a bare dotted quad is ambiguous with version strings (2.14.0.1), so only private /
    # loopback / link-local ranges are masked unconditionally; other addresses only after an
    # IP-like key. See _ip_context_ok.
    ("IP", re.compile(rf"(?<![\w.-]){_OCTET}(?:\.{_OCTET}){{3}}(?![\w.])")),
]

_PRIVATE_V4 = re.compile(r"^(10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)")
_IP_KEY_BEFORE = re.compile(r"(?i)(ip|addr|address|client|host|from|peer|remote)[\s=:\"']{1,3}$")


def _ip_context_ok(text: str, start: int, value: str) -> bool:
    """True if a dotted quad should be masked: private range, or after an IP key."""
    if _PRIVATE_V4.match(value):
        return True
    return bool(_IP_KEY_BEFORE.search(text[max(0, start - 12) : start]))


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
    if _overlaps(match.span(), protected):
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


def mask_json(value: Any, secret: bytes) -> tuple[Any, Counter[str]]:
    """Mask every string inside a JSON-like structure; `user_id` values become pseudonyms."""
    counts: Counter[str] = Counter()
    if isinstance(value, str):
        return mask_text(value, secret)
    if isinstance(value, dict):
        masked_dict = {}
        for key, item in value.items():
            if key == "user_id" and isinstance(item, str):
                masked_dict[key] = pseudonymize_user(item, secret)
                continue
            masked_dict[key], item_counts = mask_json(item, secret)
            counts += item_counts
        return masked_dict, counts
    if isinstance(value, list):
        masked_list = []
        for item in value:
            masked_item, item_counts = mask_json(item, secret)
            masked_list.append(masked_item)
            counts += item_counts
        return masked_list, counts
    return value, counts


def pseudonymize_user(user_id: str, secret: bytes) -> str:
    """Return a stable pseudonym (`user_` + 8 hex) for a user ID."""
    if re.fullmatch(r"user_[0-9a-f]{8}", user_id):
        return user_id
    return "user_" + hmac.new(secret, user_id.encode(), hashlib.sha256).hexdigest()[:8]
