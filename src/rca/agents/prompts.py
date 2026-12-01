"""Loads versioned prompt templates from src/rca/llm/prompts/<name>.md.

File format: a `version: vN` line, a `---` line, then the system prompt.
"""

from dataclasses import dataclass
from functools import cache
from importlib import resources


@dataclass(frozen=True)
class Prompt:
    """A system prompt and the version that goes into the cache key."""

    name: str
    version: str
    system: str


@cache
def load_prompt(name: str) -> Prompt:
    """Load `llm/prompts/<name>.md` once; fails if the version line or body is missing."""
    text = resources.files("rca.llm.prompts").joinpath(f"{name}.md").read_text(encoding="utf-8")
    head, _, body = text.partition("\n---\n")
    version = head.strip().removeprefix("version:").strip()
    if not version or not body.strip():
        raise ValueError(f"prompt {name}: missing version header or body")
    return Prompt(name, version, body.strip())
