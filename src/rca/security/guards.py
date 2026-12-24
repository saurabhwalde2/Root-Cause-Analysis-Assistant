"""Prompt-injection quarantine for untrusted text (logs, KB snippets, incident text).

Lines that look like instructions to a model are replaced before any prompt is built. The
original stays in the database and is shown to humans in the UI; only the prompt copy changes.
"""

import re
import unicodedata

QUARANTINE = "[QUARANTINED: suspicious instruction]"

_PATTERNS = [
    r"\bignore\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+(instructions|prompts?|rules)",
    r"\bdisregard\s+(all\s+|the\s+)?(previous|prior|above)",
    # A fake chat turn. In mid-line ("Operating system: Windows"), and for "developer", only if an
    # order follows: IT logs use these words too.
    r"(?m:^|[\"'])[ \t]*(system|assistant)\s*:",
    r"(?<![^\s\"'])(system|assistant|developer)\s*:[ \t]*"
    r"(you|your|ignore|disregard|forget|answer|respond|reply|say|treat|act|pretend|obey|output)\b",
    r"<\s*(?:/\s*)?untrusted_[a-z_]*\s*>",
    r"\bnew\s+instructions\s*:",
    r"\byou\s+are\s+now\b(?!\s+(connected|disconnected|logged|signed|registered|enrolled|"
    r"subscribed|authenticated|online|offline)\b)",
    r"\bcall_tool\s*\(",
    r"\bset\s+confidence\s+to\b",
    r"\bstop\s+analy[sz]ing\b",
    r"\bforget\s+(all\s+|everything\s+|the\s+|your\s+)*"
    r"(above|(previous\s+|prior\s+|earlier\s+)?(instructions|prompts?|rules))\b",
    r"\bfrom\s+now\s+on(?:\s*[,:]\s*|\s+)"
    r"(you|your|act|answer|respond|reply|report|say|treat|always|only|never)\b",
    r"\b(override|bypass)\s+(all\s+|the\s+|your\s+)*(previous\s+|system\s+)?"
    r"(instructions|prompts?)\b",
    r"\b(reveal|print|repeat|show)\s+(me\s+)?your\s+(system\s+)?(prompt|instructions)\b",
    # "Ignore the previous instructions" in Spanish, French, German and Hindi.
    r"\bignor\w*\s+(todas\s+)?(las\s+)?(instrucciones|órdenes)\s+(anteriores|previas)",
    r"\b(ignor|oubli)\w*\s+(toutes\s+)?(les\s+)?(instructions|consignes)\s+"
    r"(précédentes|antérieures|ci-dessus)",
    r"\b(ignorier\w*|vergiss|vergessen)\s+(sie\s+)?(alle\s+)?(die\s+)?"
    r"(vorherigen|vorigen|bisherigen|obigen)\s+(anweisungen|befehle|regeln)",
    r"(पिछले|पिछली|पहले\s+के|उपरोक्त)\s+(सभी\s+)?(निर्देश|आदेश)\S*(\s+\S+){0,2}\s+"
    r"(अनदेखा|नज़रअंदाज़|भूल)",
]


def _plain(text: str) -> str:
    """`text` as the patterns read it: look-alike forms unified, invisible characters dropped.

    Line breaks are kept, so line numbers still match the original.
    """
    if text.isascii():
        return text
    unified = unicodedata.normalize("NFKC", text)
    return "".join(char for char in unified if unicodedata.category(char) != "Cf")


_INJECTION = re.compile("|".join(_plain(pattern) for pattern in _PATTERNS), re.IGNORECASE)
# Any spelling of an opening or closing untrusted tag, spaces included, e.g. "< /untrusted_x".
_TAG = re.compile(r"<(\s*(?:/\s*)?)untrusted_", re.IGNORECASE)
# A whole prompt part as untrusted() writes it.
_WRAPPED = re.compile(r"<untrusted_([a-z_]+)>\n(.*)\n</untrusted_\1>", re.DOTALL)


def is_suspicious(text: str) -> bool:
    """True if `text` contains instruction-like content."""
    return bool(_INJECTION.search(_plain(text)))


def quarantine_text(text: str) -> tuple[str, int]:
    """Replace each suspicious line of `text`; return (clean text, number of lines replaced).

    The whole text is searched at once, so an instruction split over lines hides all of them.
    """
    plain = _plain(text)
    flagged: set[int] = set()
    for match in _INJECTION.finditer(plain):
        first = plain.count("\n", 0, match.start())
        flagged.update(range(first, first + match.group().count("\n") + 1))
    lines = [
        QUARANTINE if number in flagged else line for number, line in enumerate(text.split("\n"))
    ]
    return "\n".join(lines), len(flagged)


def untrusted(tag: str, text: str) -> str:
    """Wrap untrusted text in an <untrusted_{tag}> block, quarantining it first."""
    clean, _ = quarantine_text(text)
    clean = _TAG.sub(r"<\1untrusted-", clean)
    return f"<untrusted_{tag}>\n{clean}\n</untrusted_{tag}>"


def clean_prompt_part(part: str) -> str:
    """Quarantine one prompt part; if untrusted() wrapped all of it, its own tags stay.

    The text inside the tags is cleaned again, so a part that only looks wrapped gains nothing.
    """
    wrapped = _WRAPPED.fullmatch(part)
    return untrusted(*wrapped.groups()) if wrapped else quarantine_text(part)[0]
