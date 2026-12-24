"""Which incidents the list offers when there are more than one page."""

from rca.ui import incidents_view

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


def test_the_list_asks_once_for_the_newest_incidents(monkeypatch) -> None:
    asked: list[dict] = []

    def api(method: str, path: str, params: dict | None = None) -> Response:
        """Record what was asked for."""
        asked.append(params or {})
        return Response([3, 2, 1], 0)

    monkeypatch.setattr(incidents_view, "api", api)
    response, incidents = incidents_view.newest_incidents(mine=True)
    assert response.status_code == 200
    assert [item["incident_id"] for item in incidents] == [3, 2, 1]
    assert asked == [{"assigned_to_me": True, "newest_first": True}]


def test_a_failed_answer_is_reported_not_shown_as_an_empty_list(monkeypatch) -> None:
    monkeypatch.setattr(incidents_view, "api", lambda *a, **k: Response([], 0, status_code=500))
    response, incidents = incidents_view.newest_incidents()
    assert response.status_code == 500 and incidents == []
