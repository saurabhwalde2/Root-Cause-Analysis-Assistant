"""What a web search returns, and the solution suggested from it."""

from typing import Literal, Protocol

from pydantic import BaseModel, Field

MAX_WEB_STEPS = 5


class WebPage(BaseModel):
    """One page the search found, with the extract the search service took from it."""

    title: str
    url: str
    content: str


class WebSearch(Protocol):
    """The search port; tests use a fake."""

    def search(self, query: str) -> list[WebPage]:
        """The pages found for `query`; raises WebSearchError."""
        ...


class WebStep(BaseModel):
    """One step to try. `source` is the number of the page it comes from."""

    action: str = Field(max_length=300)
    risk: Literal["low", "medium", "high"]
    how: str = Field(default="", max_length=400)
    check: str = Field(default="", max_length=300)
    source: int


class WebSource(BaseModel):
    """A page a step comes from."""

    number: int
    title: str = Field(max_length=200)
    url: str


class WebSuggestion(BaseModel):
    """What the web search gave. It is shown beside the report and is never part of it."""

    outcome: Literal["suggested", "nothing_useful", "failed"]
    query: str = ""  # the words sent to the search service; empty if nothing was sent
    cause: str = Field(default="", max_length=600)
    steps: list[WebStep] = Field(default_factory=list, max_length=MAX_WEB_STEPS)
    sources: list[WebSource] = Field(default_factory=list)
    problem: str = ""  # why it failed, in words for the page
