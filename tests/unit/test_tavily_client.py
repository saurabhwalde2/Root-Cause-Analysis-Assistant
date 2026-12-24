"""The Tavily adapter against a fake transport: what it sends, reads and raises. No network."""

import json
from collections.abc import Callable

import httpx
import pytest

from rca.errors import WebSearchError
from rca.web.tavily_client import MAX_CONTENT, URL, TavilyClient, is_safe_link

KEY = "test-key"


def client(handler: Callable[[httpx.Request], httpx.Response]) -> TavilyClient:
    """A client whose requests go to `handler`."""
    return TavilyClient(KEY, 10, transport=httpx.MockTransport(handler))


def test_one_basic_search_is_sent_and_only_usable_pages_come_back() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        results = [
            {"title": "Good", "url": "https://example.org/a", "content": "x" * 9_000},
            {"title": "Plain http", "url": "http://example.org/b", "content": "text"},
            {"title": "Script", "url": "javascript:alert(1)", "content": "text"},
            {"title": None, "url": "https://example.org/c", "content": None},
        ]
        return httpx.Response(200, json={"results": results})

    pages = client(handler).search("no free source port")
    assert [page.url for page in pages] == ["https://example.org/a"]
    assert len(pages[0].content) == MAX_CONTENT
    assert str(seen[0].url) == URL and seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(seen[0].content) == {
        "query": "no free source port",
        "search_depth": "basic",
        "max_results": 5,
        "include_answer": False,
        "safe_search": True,
    }


@pytest.mark.parametrize("status", [400, 401, 429, 432, 500])
def test_a_refusal_never_repeats_what_tavily_wrote(status) -> None:
    refuse = client(lambda _: httpx.Response(status, json={"detail": "secret words"}))
    with pytest.raises(WebSearchError) as caught:
        refuse.search("q")
    assert "secret words" not in str(caught.value) and KEY not in str(caught.value)


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"results": [{"title": "no url"}]}'])
def test_an_unreadable_answer_is_an_error(body) -> None:
    with pytest.raises(WebSearchError, match="unreadable"):
        client(lambda _: httpx.Response(200, content=body)).search("q")


def test_a_timeout_is_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(WebSearchError, match="ReadTimeout"):
        client(handler).search("q")


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "javascript:alert(1)",
        "https://",
        "https://user:pw@example.org",
        "https://example.org/<b>",
        "https://example.org/a b",
        "https://[bad",
    ],
)
def test_unsafe_addresses_are_refused(url) -> None:
    assert not is_safe_link(url)
    assert is_safe_link("https://example.org/a?b=c#d")
