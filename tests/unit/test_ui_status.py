"""The incident status panel and the comment reading behind its offer (no API, no browser)."""

import pytest
from streamlit.testing.v1 import AppTest

from rca.ui.status_view import action_label
from rca.ui.text import suggested_status

INCIDENT = {"incident_id": "INC-2702", "severity": "SEV2", "title": "Checkout failing"}


class _Response:
    """Just enough of an httpx response for the UI."""

    def __init__(self, status_code: int, body: dict) -> None:
        """A response with this status and JSON body."""
        self.status_code = status_code
        self._body = body

    def json(self) -> dict:
        """The JSON body."""
        return self._body


@pytest.mark.parametrize(
    ("comment", "expected"),
    [
        ("Service recovered after the rollback", "resolved"),
        ("Fixed: config key restored", "resolved"),
        ("not resolved yet, still seeing 502s", "open"),
        ("Unresolved", "open"),
        ("still failing on one node", "open"),
        ("Investigating with the DB team", "in_progress"),
        ("still in progress", "in_progress"),
        ("The cause is right", None),
        ("", None),
        (None, None),
    ],
)
def test_a_comment_suggests_the_status_it_states(comment, expected) -> None:
    assert suggested_status(comment) == expected


def test_action_labels_say_what_happens() -> None:
    assert action_label("open", "in_progress") == "Someone is working on it"
    assert action_label("in_progress", "resolved") == "It's fixed"
    assert action_label("resolved", "open") == "It's broken again (reopen)"
    assert action_label("in_progress", "open") == "Nobody is working on it"


def _page() -> None:
    """The status panel for one incident, as the Investigate page draws it."""
    from rca.ui import status_view

    status_view.render(
        {"incident_id": "INC-2702", "severity": "SEV2", "title": "Checkout failing"},
        None,
        "Ops 1",
    )


@pytest.fixture
def fake_api(monkeypatch) -> list[tuple[str, str, dict | None]]:
    """Answer the panel's calls from an in-memory status; record every call."""
    import rca.ui.status_view as status_view

    calls: list[tuple[str, str, dict | None]] = []
    state = {"incident_id": "INC-2702", "status": "open", "version": 0, "history": []}

    def api(method: str, path: str, json: dict | None = None, **_: object) -> _Response:
        calls.append((method, path, json))
        if method == "POST":
            state.update(status=json["status"], version=state["version"] + 1)
            state["history"].append(
                {
                    "from_status": "open",
                    "to_status": json["status"],
                    "changed_by": json["changed_by"],
                    "changed_at": "2026-12-17T10:00:00Z",
                    "comment": json.get("comment"),
                    "verified_check": None,
                }
            )
        return _Response(200, state)

    monkeypatch.setattr(status_view, "api", api)
    return calls


def test_marking_in_progress_sends_the_change_and_shows_it(fake_api) -> None:
    page = AppTest.from_function(_page).run()
    assert not page.exception
    page.radio(key="status-target-INC-2702").set_value("in_progress").run()
    page.text_area[0].input("Rolling back the release")
    page.button[0].click().run()  # the form's submit button
    post = [call for call in fake_api if call[0] == "POST"]
    assert post == [
        (
            "POST",
            "/incidents/INC-2702/status",
            {
                "status": "in_progress",
                "version": 0,
                "comment": "Rolling back the release",
                "changed_by": "Ops 1",
            },
        )
    ]
    # The page reran after the change, so the badge already shows the new status.
    assert ":blue-badge[Being worked on]" in [element.value for element in page.markdown]


def test_a_review_comment_only_offers_the_change(fake_api) -> None:
    page = AppTest.from_function(_page)
    page.session_state["status_suggestion"] = {
        "incident_id": "INC-2702",
        "status": "resolved",
        "comment": "Recovered after the rollback",
    }
    page.run()
    assert "says the problem is fixed" in page.info[0].value
    assert not [call for call in fake_api if call[0] == "POST"]  # nothing changed yet
    yes = next(button for button in page.button if button.label == "Yes: It's fixed")
    yes.click().run()
    post = [call[2] for call in fake_api if call[0] == "POST"]
    assert post == [
        {
            "status": "resolved",
            "version": 0,
            "comment": "Recovered after the rollback",
            "changed_by": "Ops 1",
        }
    ]


def test_a_missing_note_keeps_the_form_and_a_saved_one_empties_it(fake_api) -> None:
    page = AppTest.from_function(_page).run()
    page.radio(key="status-target-INC-2702").set_value("resolved").run()
    page.button[0].click().run()  # another check was chosen, so a note is needed
    assert "add a note" in page.error[0].value
    assert not [call for call in fake_api if call[0] == "POST"]
    page.text_area[0].input("Checked by hand")
    page.button[0].click().run()
    assert [call for call in fake_api if call[0] == "POST"]
    assert page.text_area[0].value == ""
