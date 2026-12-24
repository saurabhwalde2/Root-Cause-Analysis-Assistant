"""Tavily's search API. Nothing else calls Tavily.

Messages never quote Tavily's error text, which could repeat the search words.
"""

from urllib.parse import urlsplit

import httpx

from rca.errors import WebSearchError
from rca.schemas.web import WebPage

URL = "https://api.tavily.com/search"
MAX_PAGES = 5
MAX_CONTENT = 2_000  # characters of one page's extract
_REASONS = {
    401: "the key was refused",
    429: "too many requests",
    432: "the plan's searches are used up",
    433: "the plan's searches are used up",
}


class TavilyClient:
    """The WebSearch port over Tavily's REST API."""

    def __init__(
        self, api_key: str, timeout_s: int, transport: httpx.BaseTransport | None = None
    ) -> None:
        """Create the HTTP client; tests pass a `transport`."""
        self._http = httpx.Client(
            headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout_s, transport=transport
        )

    def search(self, query: str) -> list[WebPage]:
        """The pages found, without those whose address is not plain https."""
        body = {
            "query": query,
            "search_depth": "basic",
            "max_results": MAX_PAGES,
            "include_answer": False,
            "safe_search": True,
        }
        try:
            response = self._http.post(URL, json=body)
        except httpx.HTTPError as exc:
            raise WebSearchError(f"no answer: {type(exc).__name__}") from None
        if response.status_code != 200:
            status = response.status_code
            raise WebSearchError(_REASONS.get(status, f"status {status}"))
        try:
            pages = [
                WebPage(
                    title=(found.get("title") or "")[:200],
                    url=found["url"],
                    content=(found.get("content") or "")[:MAX_CONTENT],
                )
                for found in response.json()["results"][:MAX_PAGES]
            ]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise WebSearchError("unreadable answer") from None
        return [page for page in pages if is_safe_link(page.url) and page.content.strip()]


def is_safe_link(url: str) -> bool:
    """True for an https address with a host and no user name or odd characters in it."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return False
    odd = not url.isprintable() or any(char in url for char in " \\<>\"'")
    return parts.scheme == "https" and bool(host) and "@" not in parts.netloc and not odd
