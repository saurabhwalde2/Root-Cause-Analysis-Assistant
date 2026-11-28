"""Retrieval results and the change analysis that feeds the query."""

from datetime import datetime

from pydantic import BaseModel, Field

from rca.schemas.evidence import Evidence
from rca.taxonomy import ServiceId


class KbHit(BaseModel):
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
        return f"kb:{self.chunk_id}"


class KnowledgeResult(BaseModel):
    query_text: str
    query_codes: list[str]
    hits: list[KbHit] = Field(default_factory=list, max_length=10)
    relevant: bool
    top_cosine: float = 0.0
    attempts: int = 1
    origin_code: str | None = None  # the origin's main error code, if it has one
    origin_code_known: bool = False  # True if any retrieved document lists origin_code
    # The best matching document's Resolution chunk, when search ranked it out of the hits.
    resolution: KbHit | None = None

    @property
    def shown_hits(self) -> list[KbHit]:
        """What the model is shown: the search hits, plus the Resolution chunk if there is one."""
        return [*self.hits, self.resolution] if self.resolution else list(self.hits)

    def evidence(self) -> list[Evidence]:
        return [
            Evidence(
                ref_id=hit.ref_id, kind="kb", snippet=hit.content[:400], score=round(hit.rrf, 4)
            )
            for hit in self.hits
        ]


class ChangeCandidate(BaseModel):
    change_id: str
    service: ServiceId
    change_type: str
    ts: datetime
    minutes_before_first_error: float
    summary: str
    relevance: str  # "high" | "low"

    @property
    def ref_id(self) -> str:
        return f"chg:{self.change_id}"


class ChangeReport(BaseModel):
    candidates: list[ChangeCandidate] = Field(default_factory=list, max_length=5)
    top: ChangeCandidate | None = None
