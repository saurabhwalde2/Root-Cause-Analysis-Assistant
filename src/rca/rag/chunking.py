"""Split knowledge-base Markdown into chunks: one per `##` section, long sections windowed.

Each chunk starts with a short context header so it is identifiable in both the embedding and
the full-text index: `[known_issue KI-007 | payment-service | PAY-4012] <title>`.
"""

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
# At the start, on a new line, or after the end of a sentence.
_STEP_NUMBER = re.compile(r"(?:^|\n|(?<=[.;])\s)\s*\d{1,2}[.)]\s+")


@dataclass(frozen=True)
class KbDocument:
    """A parsed knowledge-base file: front-matter fields and its sections."""

    doc_id: str
    doc_type: str
    title: str
    services: tuple[str, ...]
    error_codes: tuple[str, ...]
    category: str | None
    sections: tuple[tuple[str, str], ...]
    source_path: str
    sha256: str


@dataclass(frozen=True)
class Chunk:
    """One indexed piece of a document, with its stable `doc#cN` ID."""

    chunk_id: str  # "{doc_id}#c{n}"
    doc_id: str
    index: int
    content: str
    sections: tuple[str, ...] = field(default_factory=tuple)


def parse_document(path: Path, root: Path | None = None) -> KbDocument:
    """Parse one Markdown file with YAML front-matter into a KbDocument."""
    # utf-8-sig: some Windows programs put a mark (BOM) at the start of the file.
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    front_matter = FRONT_MATTER.match(raw)
    if not front_matter:
        raise ValueError(f"{path}: missing front-matter")
    meta = yaml.safe_load(front_matter.group(1)) or {}
    for name in ("services", "error_codes"):
        values = meta.get(name) or []
        # A bare `PAY-5041` would be read letter by letter, and the code never found.
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise ValueError(f"{path}: {name} must be a list in square brackets")
    body = raw[front_matter.end() :]
    sections: list[tuple[str, str]] = []
    for raw_block in re.split(r"(?m)^## ", body):
        block = raw_block.strip()
        if not block:
            continue
        heading, _, text = block.partition("\n")
        sections.append((heading.strip(), " ".join(text.split())))
    source_path = path.relative_to(root).as_posix() if root else path.name
    return KbDocument(
        doc_id=str(meta["doc_id"]),
        doc_type=str(meta["doc_type"]),
        title=str(meta["title"]),
        services=tuple(meta.get("services") or ()),
        error_codes=tuple(meta.get("error_codes") or ()),
        category=(str(meta["category"]) if meta.get("category") else None),
        sections=tuple(sections),
        source_path=source_path,
        sha256=hashlib.sha256(raw.encode()).hexdigest(),
    )


def fix_steps(text: str) -> list[str]:
    """The steps of a fix, each on one line and without its number.

    Steps are numbered ("1. ...") or, without numbers, one per line. A line that starts with
    "Where:", "How:" or "Check:" belongs to the step above it.
    """
    if _STEP_NUMBER.match(text):
        parts = _STEP_NUMBER.split(text)
    else:
        parts = re.split(r"\n(?!\s*(?:Where|How|Check):)", text)
    return [" ".join(part.split()) for part in parts if part.strip()]


def _header(doc: KbDocument) -> str:
    """The context line every chunk starts with: type, ID, services, codes, title."""
    parts = [f"{doc.doc_type} {doc.doc_id}"]
    if doc.services:
        parts.append(", ".join(doc.services))
    if doc.error_codes:
        parts.append(", ".join(doc.error_codes))
    return f"[{' | '.join(parts)}] {doc.title}"


def _windows(text: str, size: int, overlap: int) -> list[str]:
    """Split text into pieces of at most `size` characters that overlap by about `overlap`."""
    if len(text) <= size:
        return [text]
    pieces, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):  # break on a space, not mid-word
            space = text.rfind(" ", start + size // 2, end)
            end = space if space > start else end
        pieces.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return pieces


def chunk_document(doc: KbDocument, max_chars: int = 1200, overlap: int = 150) -> list[Chunk]:
    """Return the chunks of `doc`, numbered from 1 in document order."""
    header = _header(doc)
    budget = max(200, max_chars - len(header) - 2)
    chunks: list[Chunk] = []
    for heading, text in doc.sections:
        for piece in _windows(f"{heading}: {text}", budget, overlap):
            number = len(chunks) + 1
            chunk_id = f"{doc.doc_id}#c{number}"
            chunks.append(Chunk(chunk_id, doc.doc_id, number, f"{header}\n{piece}", (heading,)))
    return chunks
