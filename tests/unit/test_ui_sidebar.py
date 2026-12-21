"""Which incidents the sidebar's picker offers when there are more than one page."""

import pytest

from rca.ui import sidebar

PAGE = 500


class Response:
    """One page of the incident list, as the API returns it."""

    def __init__(self, incidents: list[int], offset: int, status_code: int = 200) -> None:
        """The incidents after `offset`, oldest first."""
        self.status_code = status_code
        self.headers = {"x-total-count": str(len(incidents))}
        self._page = [{"incident_id": n} for n in incidents[offset : offset + PAGE]]

    def json(self) -> list[dict]:
        """The page's rows."""
        return self._page


@pytest.mark.parametrize("total", [0, 3, 500, 501, 1200])
def test_the_picker_offers_the_newest_incidents_first(monkeypatch, total: int) -> None:
    def api(method: str, path: str, params: dict | None = None) -> Response:
        return Response(list(range(total)), (params or {}).get("offset", 0))

    monkeypatch.setattr(sidebar, "api", api)
    response, incidents = sidebar.newest_incidents()
    assert response.status_code == 200
    newest = list(range(total))[::-1][:PAGE]
    assert [item["incident_id"] for item in incidents] == newest


def test_a_failed_second_page_is_reported_not_shown_as_the_newest(monkeypatch) -> None:
    pages = iter([Response(list(range(600)), 0), Response([], 0, status_code=500)])
    monkeypatch.setattr(sidebar, "api", lambda *args, **kwargs: next(pages))
    response, incidents = sidebar.newest_incidents()
    assert response.status_code == 500 and incidents == []
