"""The Analyze flow when a run outlasts the page's polling: resume it, never start another."""

from streamlit.testing.v1 import AppTest

import rca.ui.incident as incident


class _Response:
    """Just enough of an httpx response for the UI."""

    def __init__(self, status_code: int, body: dict) -> None:
        """A response with this status and JSON body."""
        self.status_code = status_code
        self._body = body

    def json(self) -> dict:
        """The JSON body."""
        return self._body


def _page() -> None:
    """The Analyze button for one incident, keeping the finished run in the session."""
    import streamlit as st

    from rca.ui import incident

    finished = incident.analyze_button("INC-2253")
    if finished is not None:
        st.session_state["finished"] = finished["status"]


def test_a_run_that_outlasts_polling_is_resumed_not_restarted(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []
    state = {"status": "running"}

    def fake_api(method: str, path: str, **_: object) -> _Response:
        """Record the call; POST starts run r-1, GET returns its current status."""
        calls.append((method, path))
        if method == "POST":
            return _Response(202, {"run_id": "r-1"})
        return _Response(200, {"status": state["status"], "steps": []})

    monkeypatch.setattr(incident, "api", fake_api)
    monkeypatch.setattr(incident, "MAX_POLLS", 2)
    monkeypatch.setattr(incident, "POLL_SECONDS", 0)

    page = AppTest.from_function(_page).run()
    page.button[0].click().run()  # Analyze: polling ends while the run is still going
    assert page.session_state["unfinished_run"] == ("INC-2253", "r-1")
    assert [button.label for button in page.button] == [
        "Analyze incident",
        incident.KEEP_FOLLOWING,
    ]

    state["status"] = "completed"
    page.button(key="keep_following").click().run()
    assert page.session_state["finished"] == "completed"
    assert "unfinished_run" not in page.session_state
    assert [method for method, _ in calls].count("POST") == 1  # no second run was started


def test_a_failed_check_does_not_lose_the_run(monkeypatch) -> None:
    calls: list[str] = []
    answers = iter([None, _Response(200, {"status": "completed", "steps": []})])

    def fake_api(method: str, path: str, **_: object) -> _Response | None:
        """POST starts run r-1; the first check gets no answer, the second finds it finished."""
        calls.append(method)
        return _Response(202, {"run_id": "r-1"}) if method == "POST" else next(answers)

    monkeypatch.setattr(incident, "api", fake_api)
    page = AppTest.from_function(_page).run()
    page.button[0].click().run()
    assert "Lost contact" in page.status[0].label
    page.button(key="keep_following").click().run()
    assert page.session_state["finished"] == "completed" and calls.count("POST") == 1
