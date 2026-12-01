"""Evidence items and the reference-ID format every citation must follow."""

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# kb:KI-007#c2 · log:88123 · chg:CHG-311
REF_ID = r"(?:kb:[A-Z]+-[\w-]+#c\d+|log:\d+|chg:CHG-\d+)"
REF_ID_PATTERN = re.compile(rf"^{REF_ID}$")


def is_ref_id(value: str) -> bool:
    """Return True if `value` is a well-formed evidence reference."""
    return bool(REF_ID_PATTERN.match(value))


class Evidence(BaseModel):
    """One cited item shown with a report: a KB chunk, a log line or a change."""

    ref_id: str
    kind: Literal["kb", "log", "change"]
    snippet: str = Field(max_length=400)
    score: float

    @field_validator("ref_id")
    @classmethod
    def _check_ref(cls, value: str) -> str:
        """Reject a reference that does not follow the citation format."""
        if not is_ref_id(value):
            raise ValueError(f"malformed ref id: {value!r}")
        return value
