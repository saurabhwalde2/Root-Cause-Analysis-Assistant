"""Evidence items and the reference-ID format every citation must follow."""

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# kb:KI-007#c2 · log:88123 · chg:CHG-311
REF_ID_PATTERN = re.compile(r"^(kb:[A-Z]+-[\w-]+#c\d+|log:\d+|chg:CHG-\d+)$")


def is_ref_id(value: str) -> bool:
    """Return True if `value` is a well-formed evidence reference."""
    return bool(REF_ID_PATTERN.match(value))


class Evidence(BaseModel):
    ref_id: str
    kind: Literal["kb", "log", "change"]
    snippet: str = Field(max_length=400)
    score: float

    @field_validator("ref_id")
    @classmethod
    def _check_ref(cls, v: str) -> str:
        if not is_ref_id(v):
            raise ValueError(f"malformed ref id: {v!r}")
        return v
