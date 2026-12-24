"""Retrieval results and the change analysis that feeds the query."""

from datetime import datetime

from pydantic import BaseModel, Field

from rca.taxonomy import ServiceId

MAX_HITS = 10  # the most documents one search returns


class KbHit(BaseModel):
    """One retrieved chunk with its document's metadata and scores."""

    chunk_id: str
    doc_id: str
    doc_type: str
    title: str
    category: str | None
    content: str
    cosine: float
    rrf: float
    code_match: bool
    doc_codes: list[str] = Field(default_factory=list)

    @property
    def ref_id(self) -> str:
        """The citation form, e.g. `kb:KI-007#c2`."""
        return f"kb:{self.chunk_id}"


class KnowledgeResult(BaseModel):
    """What knowledge search returned and whether it is relevant."""

    query_text: str
    query_codes: list[str]
    hits: list[KbHit] = Field(default_factory=list, max_length=MAX_HITS)
    relevant: bool
    top_cosine: float = 0.0
    attempts: int = 1
    origin_code: str | None = None  # the origin's main error code, if it has one
    origin_code_known: bool = False  # True if any retrieved document lists origin_code
    # The best matching document's Resolution, when the hits do not hold all of it.
    resolution: KbHit | None = None

    @property
    def shown_hits(self) -> list[KbHit]:
        """What the model is shown: the search hits, plus the Resolution if there is one.

        A hit with only the first part of that Resolution is left out: the whole replaces it.
        """
        if self.resolution is None:
            return list(self.hits)
        others = [hit for hit in self.hits if hit.chunk_id != self.resolution.chunk_id]
        return [*others, self.resolution]


class ChangeCandidate(BaseModel):
    """A change before the first error, and how relevant it looks."""

    change_id: str
    service: ServiceId
    change_type: str
    ts: datetime
    minutes_before_first_error: float
    summary: str
    relevance: str  # "high" | "low"

    @property
    def ref_id(self) -> str:
        """The citation form, e.g. `chg:CHG-311`."""
        return f"chg:{self.change_id}"


class ChangeReport(BaseModel):
    """Changes before the first error, most relevant first."""

    candidates: list[ChangeCandidate] = Field(default_factory=list, max_length=5)
    top: ChangeCandidate | None = None
