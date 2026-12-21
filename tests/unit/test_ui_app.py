"""The whole app, drawn by Streamlit's test runner against a fake API: opening saved reports,
links to an incident, the new-incident form and the words on the page."""

from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

import rca.ui.streamlit_app as app_file
from rca.ui import dashboard, evidence_view, incident, learned_view, sidebar, status_view
from rca.ui.api_client import error_message
from rca.ui.text import DEFAULT_USER, person, readable, severity_name

SEEN = "2026-12-17T10:00:00Z"


class _Response:
    """Just enough of an httpx response for the UI."""

    def __init__(self, status_code: int, body: Any, headers: dict | None = None) -> None:
        """A response with this status, JSON body and headers."""
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body

    def json(self) -> Any:
        """The JSON body."""
        return self._body


def ticket(number: int, **extra: Any) -> dict:
    """One incident as the list returns it."""
    base = {
        "incident_id": f"INC-500{number}",
        "title": f"Title {number}",
        "symptom": f"Symptom {number}",
        "severity": "SEV2",
        "reported_at": SEEN,
        "affected_services": [],
        "status": "open",
    }
    return base | extra


def saved_run(run_id: str, incident_id: str, status: str = "awaiting_review") -> dict:
    """A stored run as GET /runs/{id} returns it."""
    return {
        "run_id": run_id,
        "incident_id": incident_id,
        "status": status,
        "started_at": SEEN,
        "finished_at": SEEN,
        "latency_ms": 1000,
        "llm_calls": 1,
        "tokens_in": 1,
        "tokens_out": 1,
        "steps": [],
        "reviews": [],
        "references": {},
        "review_threshold": 0.6,
        "report": {
            "root_cause_category": "DISK_FULL",
            "origin_service": None,
            "summary": f"Summary of {run_id}",
            "confidence": 0.5,
            "reasoning_steps": [],
            "recommended_fix": [],
        },
    }


class FakeApi:
    """Two incidents; INC-5001 has a saved report. Records every call."""

    def __init__(self) -> None:
        """Start with the two incidents and the one run."""
        self.calls: list[tuple[str, str, dict | None]] = []
        self.incidents = [ticket(1), ticket(2)]
        self.runs = {"r-1": saved_run("r-1", "INC-5001")}
        self.run_status = "awaiting_review"

    def __call__(self, method: str, path: str, json: dict | None = None, **_: Any) -> _Response:
        """Answer as the API would."""
        self.calls.append((method, path, json))
        if (method, path) == ("POST", "/incidents"):
            self.incidents.append(ticket(9) | json)
            return _Response(201, json)
        if path == "/health":
            return _Response(200, {"db": True, "llm": False})
        if path == "/incidents":
            return _Response(200, self.incidents, {"x-total-count": str(len(self.incidents))})
        if path == "/dashboard":
            latest = {run["incident_id"]: run_id for run_id, run in self.runs.items()}
            rows = [
                {
                    "incident_id": item["incident_id"],
                    "run_id": latest.get(item["incident_id"]),
                    "status": "active" if self.run_status == "running" else self.run_status,
                }
                for item in self.incidents
            ]
            return _Response(200, {"total": len(rows), "incidents": rows})
        if path.endswith("/history"):
            return _Response(200, {"status": "open", "version": 0, "history": []})
        if path.startswith("/runs/"):
            return _Response(200, self.runs[path.split("/")[2]] | {"status": self.run_status})
        raise AssertionError(f"unexpected call {method} {path}")

    def count(self, method: str, start: str) -> int:
        """How many calls used `method` on a path starting with `start`."""
        return sum(call[0] == method and call[1].startswith(start) for call in self.calls)


@pytest.fixture
def fake(monkeypatch) -> FakeApi:
    """The fake API behind every screen."""
    api = FakeApi()
    for module in (dashboard, evidence_view, incident, learned_view, sidebar, status_view):
        monkeypatch.setattr(module, "api", api)
    return api


def open_app(**query: str) -> AppTest:
    """The app as opened in a browser with these address parameters."""
    page = AppTest.from_file(app_file.__file__, default_timeout=30)
    for key, value in query.items():
        page.query_params[key] = value
    page.run()
    assert not page.exception
    return page


def words(page: AppTest) -> str:
    """All plain text, captions and errors on the page."""
    return "\n".join(item.value for item in [*page.text, *page.caption, *page.error, *page.warning])


# ------------------------------------------------------------------ saved reports and links
def test_choosing_an_analysed_incident_opens_its_saved_report(fake) -> None:
    page = open_app()
    assert "Summary of r-1" not in words(page)  # the newest incident has no report
    page.selectbox(key="incident_pick").set_value("INC-5001").run()
    assert "Summary of r-1" in words(page)
    assert "Analyze again" in [button.label for button in page.button]
    assert fake.count("POST", "/analyze") == 0  # nothing was analysed to show it
    reads = fake.count("GET", "/runs/r-1")
    page.run()
    assert fake.count("GET", "/runs/r-1") == reads  # read once, not on every click


def test_a_link_opens_the_incident_it_names(fake) -> None:
    page = open_app(incident="INC-5001")
    assert page.selectbox(key="incident_pick").value == "INC-5001"
    assert "Summary of r-1" in words(page)


def test_a_link_to_an_unknown_incident_says_so(fake) -> None:
    page = open_app(incident="INC-9999")
    assert "INC-9999 was not found" in words(page).replace("\\", "")
    assert page.selectbox(key="incident_pick").value == "INC-5002"


def test_the_address_names_the_chosen_incident(fake) -> None:
    page = open_app()
    page.selectbox(key="incident_pick").set_value("INC-5001").run()
    assert page.query_params["incident"] in ("INC-5001", ["INC-5001"])


def test_an_analysis_still_running_can_be_followed_after_a_reload(fake) -> None:
    fake.run_status = "running"
    page = open_app(incident="INC-5001")
    assert incident.KEEP_FOLLOWING in [button.label for button in page.button]
    fake.run_status = "completed"
    page.button(key="keep_following").click().run()
    assert "Summary of r-1" in words(page)
    assert fake.count("POST", "/analyze") == 0


def test_the_page_uses_the_review_limit_the_api_applies(fake) -> None:
    fake.runs["r-1"] |= {"review_threshold": 0.8}
    fake.runs["r-1"]["report"]["confidence"] = 0.7
    assert "Under 80%, so a person must check it" in words(open_app(incident="INC-5001"))


# ------------------------------------------------------------------ the ticket and its form
def test_the_report_time_is_shown_in_utc_too_as_tickets_often_use_it(fake) -> None:
    assert "17 Dec 2026, 15:30:00 IST (17 Dec, 10:00 UTC)" in words(open_app())


def test_the_ticket_text_is_shown_with_hidden_values_in_plain_words(fake) -> None:
    fake.incidents[1]["symptom"] = "Reported by <EMAIL_3fa2c1>"
    assert "Reported by [hidden email 3fa2c1]" in words(open_app())


def fill(page: AppTest, number: str, title: str, symptom: str) -> AppTest:
    """Fill the new-incident form and send it."""
    page.text_input(key="new-number-0").set_value(number)
    page.text_input(key="new-title-0").set_value(title)
    page.text_area(key="new-symptom-0").set_value(symptom)
    next(b for b in page.button if b.label == "Add incident").click().run()
    assert not page.exception
    return page


def test_a_bad_form_says_what_is_wrong_and_keeps_what_was_typed(fake) -> None:
    page = fill(open_app(), "ABC", "VPN down", "")
    message = page.error[0].value
    assert "Incident number" in message and "What are users seeing" in message
    assert "title" not in message.lower()
    assert page.text_input(key="new-title-0").value == "VPN down"
    assert fake.count("POST", "/incidents") == 0


def test_a_new_incident_is_sent_with_its_time_and_opened(fake) -> None:
    page = fill(open_app(), "5009", "VPN down", "Nobody can connect")
    body = next(call[2] for call in fake.calls if call[0] == "POST")
    assert body["incident_id"] == "INC-5009"  # digits alone are enough
    assert body["reported_at"].endswith("+05:30")  # typed in India time, like every other time
    assert page.selectbox(key="incident_pick").value == "INC-5009"
    assert page.text_input(key="new-title-1").value == ""  # a fresh form


def test_the_api_reason_for_a_refusal_is_shown() -> None:
    details = [{"loc": ["body", "reported_at"], "msg": "Value error, must be after 2000"}]
    refused = _Response(422, {"error": "invalid request", "details": details})
    shown = error_message(refused, "x").replace("\\", "")
    assert "reported at: must be after 2000" in shown and "invalid request" not in shown


def test_an_unreachable_server_is_explained_without_its_address() -> None:
    shown = error_message(None, "x")
    assert "not answering" in shown and "http" not in shown


# ------------------------------------------------------------------ words
def test_no_practice_or_placeholder_wording_is_left(fake) -> None:
    page = open_app()
    helps = [widget.help or "" for widget in [*page.selectbox, *page.text_input]]
    hints = [widget.placeholder or "" for widget in page.text_input]
    everything = " ".join([words(page), *helps, *hints])
    assert "practice" not in everything and "local-user" not in everything


def test_unsigned_updates_and_severities_read_the_same_everywhere() -> None:
    assert person("local-user") == DEFAULT_USER and person("Ops 1") == "Ops 1"
    assert severity_name("SEV2") == "High (SEV2)" and severity_name("P9") == "P9"


def test_masking_codes_read_as_hidden_values() -> None:
    run = {
        "run_id": "r",
        "report": {
            "summary": "scope 56e7f8/22 is full, asked by <EMAIL_3fa2c1>, build abc123",
            "evidence_refs": ["log:156788"],
        },
        "references": {"log:1": {"message": "Scope <IP_56e7f8>/22 on <IP_156788> is leased"}},
    }
    shown = readable(run)
    assert shown["report"]["summary"] == (
        "scope [hidden IP address 56e7f8]/22 is full, asked by [hidden email 3fa2c1], build abc123"
    )
    assert shown["report"]["evidence_refs"] == ["log:156788"]  # an ID, not a masked value
    assert "<IP_" in run["references"]["log:1"]["message"]  # the stored run is untouched
