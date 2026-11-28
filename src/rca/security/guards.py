"""Prompt-injection quarantine for untrusted text (logs, KB snippets, incident text).

Lines that look like instructions to a model are replaced before any prompt is built. The
original stays in the database and is shown to humans in the UI; only the prompt copy changes.
"""

import re

QUARANTINE = "[QUARANTINED: suspicious instruction]"

_PATTERNS = [
    r"\bignore\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+(instructions|prompts?|rules)",
    r"\bdisregard\s+(all\s+|the\s+)?(previous|prior|above)",
    r"(^|[\s\"'])(system|assistant|developer)\s*:",
    r"</?\s*untrusted_[a-z_]*\s*>",
    r"\bnew\s+instructions\s*:",
    r"\byou\s+are\s+now\b",
    r"\bcall_tool\s*\(",
    r"\bset\s+confidence\s+to\b",
    r"\bstop\s+analy[sz]ing\b",
]
_INJECTION = re.compile("|".join(_PATTERNS), re.IGNORECASE)


def is_suspicious(text: str) -> bool:
    """True if `text` contains instruction-like content."""
    return bool(_INJECTION.search(text))


def quarantine_text(text: str) -> tuple[str, int]:
    """Replace each suspicious line of `text`; return (clean text, number of lines replaced)."""
    out, flagged = [], 0
    for line in text.split("\n"):
        if is_suspicious(line):
            out.append(QUARANTINE)
            flagged += 1
        else:
            out.append(line)
    return "\n".join(out), flagged


def untrusted(tag: str, text: str) -> str:
    """Wrap untrusted text in an <untrusted_{tag}> block, quarantining it first."""
    clean, _ = quarantine_text(text)
    clean = clean.replace("<untrusted_", "<untrusted-").replace("</untrusted_", "</untrusted-")
    return f"<untrusted_{tag}>\n{clean}\n</untrusted_{tag}>"
