"""The whole app, drawn by Streamlit's test runner against a fake API: opening saved reports,
links to an incident, the new-incident form and the words on the page."""

from copy import deepcopy
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

import rca.ui.streamlit_app as app_file
from rca.ui import (
    dashboard,
    evidence_view,
    incident,
    learned_view,
    review_view,
    sidebar,
    status_view,
    team_view,
)
from rca.ui.api_client import error_message
from rca.ui.text import DEFAULT_USER, person, readable, severity_name

SEEN = "2026-12-17T10:00:00Z"


class _Response:
    """Just enough of an httpx response for the UI."""

    def __init__(self, status_code: int, body: Any, headers: dict | None = None) -> None:
        """A response with this status, JSON body and headers."""
        self.status_code = status_code
        self.headers = headers or {}
        self._body = deepcopy(body)  # as over HTTP: a later change does not reach the page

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


def past_review(reviewer: str, decision: str, comments: str | None = None) -> dict:
    """A stored review as a run lists it."""
    return {
        "decision": decision,
        "reviewer": reviewer,
        "reviewed_at": SEEN,
        "comments": comments,
    }


class FakeApi:
    """Two incidents; INC-5001 has a saved report. Records every call."""

    def __init__(self) -> None:
        """Start with the two incidents and the one run."""
        self.calls: list[tuple[str, str, dict | None]] = []
        self.incidents = [ticket(1), ticket(2)]
        self.runs = {"r-1": saved_run("r-1", "INC-5001")}
        self.run_status = "awaiting_review"
        self.page_size = 500  # the most incidents one answer holds
        self.user: dict | None = {"username": "ops-1", "role": "member"}
        self.health = _Response(200, {"status": "ok", "db": True, "llm": False})
        self.new: list[dict] = []  # assignments this person has not opened

    def __call__(
        self, method: str, path: str, json: dict | None = None, params: dict | None = None
    ) -> _Response:
        """Answer as the API would."""
        self.calls.append((method, path, json))
        if (method, path) == ("POST", "/incidents"):
            self.incidents.append(ticket(9) | json)
            return _Response(201, json)
        if path == "/me":
            if self.user is None:
                return _Response(401, {"error": "sign in"})
            return _Response(200, self.user | {"new_assignments": list(self.new)})
        if path.endswith("/seen"):
            self.new = [item for item in self.new if item["incident_id"] != path.split("/")[2]]
            return _Response(204, None)
        if path == "/me/password":
            if json["current_password"] != "the old password":
                return _Response(403, {"error": "the current password is not right"})
            return _Response(204, None)
        if path == "/users":
            account = {"role": "member", "active": True, "created_at": SEEN}
            return _Response(200, [{"username": name} | account for name in ("lead-1", "ops-1")])
        if path.startswith("/users/"):
            return _Response(200, {})
        if path.endswith("/assign"):
            wanted = next(i for i in self.incidents if i["incident_id"] == path.split("/")[2])
            wanted["assigned_to"] = json["assigned_to"]
            return _Response(200, wanted)
        if path == "/health":
            return self.health
        if path == "/incidents":
            params = params or {}
            start = params.get("offset", 0)
            found = [
                item
                for item in self.incidents
                if not params.get("assigned_to_me")
                or item.get("assigned_to") == self.user["username"]
            ]
            page = found[start : start + self.page_size]
            return _Response(200, page, {"x-total-count": str(len(found))})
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
        if path.endswith("/latest-run"):
            wanted = path.split("/")[2]
            runs = [run for run in self.runs.values() if run["incident_id"] == wanted]
            return _Response(200, {"run": runs[-1] | {"status": self.run_status} if runs else None})
        if path.endswith("/history"):
            return _Response(200, {"status": "open", "version": 0, "history": []})
        if path.startswith("/incidents/"):
            wanted = path.split("/")[2]
            found = next((i for i in self.incidents if i["incident_id"] == wanted), None)
            return _Response(200, found) if found else _Response(404, {"error": "not found"})
        if path.endswith("/review"):
            run = self.runs[path.split("/")[2]]
            if json["reviews_seen"] != len(run["reviews"]):
                return _Response(409, {"error": "someone else reviewed this report"})
            run["reviews"].append(past_review(self.user["username"], json["decision"]))
            self.run_status = "completed"
            return _Response(200, run | {"status": self.run_status})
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
    screens = (dashboard, evidence_view, incident, learned_view, sidebar, status_view, team_view)
    for module in (*screens, review_view):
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


# ------------------------------------------------------------------ who is signed in
def test_without_a_session_the_page_shows_only_the_way_to_sign_in(fake) -> None:
    fake.user = None
    page = open_app()
    assert "signed out" in page.subheader[0].value and "/sign-in" in page.markdown[-1].value
    assert [path for _, path, _ in fake.calls] == ["/me"]  # nothing else is asked for


def test_a_member_sees_who_has_the_incident_but_cannot_assign_it(fake) -> None:
    page = open_app(incident="INC-5001")
    assert "Assigned to nobody" in words(page)
    assert "Assign" not in [button.label for button in page.button]
    assert fake.count("GET", "/users") == 0
    assert "Signed in as ops" in words(page).replace("\\", "")


@pytest.mark.parametrize(
    ("db", "message"), [(False, "database is not answering"), (True, "Another copy of the app")]
)
def test_an_unhealthy_server_is_explained_and_nothing_else_is_asked(fake, db, message) -> None:
    fake.health = _Response(503, {"status": "degraded", "db": db, "llm": False})
    page = open_app(incident="INC-5001")
    assert message in words(page)
    assert fake.count("GET", "/incidents") == 0


@pytest.mark.parametrize(
    ("current", "new", "again", "message", "sent"),
    [
        ("the old password", "a new password", "a new password", "Your password is changed", 1),
        ("a wrong one", "a new password", "a new password", "current password is not right", 1),
        ("the old password", "a new password", "a new passwort", "passwords are different", 0),
        ("the old password", "short", "short", "12 to 200 characters", 0),
    ],
    ids=["changed", "wrong", "different", "short"],
)
def test_changing_your_own_password(fake, current, new, again, message, sent) -> None:
    page = open_app()
    for label, text in (
        ("Current password", current),
        ("New password", new),
        ("New password again", again),
    ):
        next(box for box in page.text_input if box.label == label).set_value(text)
    next(button for button in page.button if button.label == "Save password").click()
    page.run()
    assert not page.exception
    assert message in words(page) + " ".join(toast.value for toast in page.toast)
    assert fake.count("POST", "/me/password") == sent


def test_a_new_member_can_add_an_incident_from_the_sidebar(fake) -> None:
    fake.incidents = []
    page = open_app()
    assert "Add an incident" in [box.label for box in page.sidebar.expander]
    assert not page.main.text_input


def test_a_lead_assigns_an_incident(fake) -> None:
    fake.user = {"username": "lead-1", "role": "lead"}
    page = open_app(incident="INC-5001")
    page.selectbox(key="assign-INC-5001-None").set_value("ops-1").run()
    next(button for button in page.button if button.label == "Assign").click().run()
    assert not page.exception
    assert ("POST", "/incidents/INC-5001/assign", {"assigned_to": "ops-1"}) in fake.calls
    assert page.selectbox(key="assign-INC-5001-ops-1").value == "ops-1"


def new_labels(page: AppTest) -> list[str]:
    """The buttons that open newly assigned incidents."""
    return [button.label for button in page.sidebar.button if (button.key or "")[:4] == "new-"]


def test_new_assignments_are_listed_until_they_are_opened(fake) -> None:
    fake.new = [
        {"incident_id": f"INC-500{n}", "title": f"Title {n}", "assigned_by": "lead-1"}
        for n in (2, 1)
    ]
    page = open_app()  # opens INC-5002, the newest
    assert "assigned this incident to you" in page.main.info[0].value
    assert "1 new incident assigned" in page.sidebar.info[0].value
    assert len(new_labels(page)) == 1 and "5001" in new_labels(page)[0]
    page.button(key="new-INC-5001").click().run()
    assert not page.exception
    assert page.selectbox(key="incident_pick").value == "INC-5001"
    assert "assigned this incident to you" in page.main.info[0].value
    assert new_labels(page) == [] and not page.sidebar.info
    assert fake.count("POST", "/incidents/") == 2
    page.run()  # the words stay while it is open, and it is marked only once
    assert "assigned this incident to you" in page.main.info[0].value
    page.selectbox(key="incident_pick").set_value("INC-5002").run()
    assert not page.main.info and fake.count("POST", "/incidents/") == 2


def test_the_filter_offers_only_incidents_assigned_to_this_person(fake) -> None:
    fake.incidents[0]["assigned_to"] = "ops-1"
    page = open_app(incident="INC-5002")
    page.toggle(key="only_assigned_to_me").set_value(True).run()
    assert not page.exception
    picker = page.selectbox(key="incident_pick")
    assert picker.value == "INC-5001" and len(picker.options) == 1
    assert picker.proto.set_value  # the browser is told, or the box would keep the old name
    page.toggle(key="only_assigned_to_me").set_value(False).run()
    picker = page.selectbox(key="incident_pick")
    assert picker.value == "INC-5001" and len(picker.options) == 2


def test_the_filter_can_be_turned_off_when_nothing_is_assigned(fake) -> None:
    page = open_app()
    page.toggle(key="only_assigned_to_me").set_value(True).run()
    assert not page.exception
    assert "No incidents are assigned to you" in page.sidebar.info[0].value
    page.toggle(key="only_assigned_to_me").set_value(False).run()
    assert page.selectbox(key="incident_pick").value == "INC-5002"


def test_another_person_in_the_same_tab_starts_afresh(fake) -> None:
    page = open_app(incident="INC-5001")
    assert "Summary of r-1" in words(page)
    fake.user = {"username": "ops-2", "role": "member"}
    fake.incidents, fake.runs = [], {}
    page.run()
    assert "Summary of r-1" not in words(page) and "run" not in page.session_state


def _team_page() -> None:
    """The Team page."""
    from rca.ui import team_view

    team_view.render_page()


def test_a_lead_changes_an_account(fake) -> None:
    page = AppTest.from_function(_team_page, default_timeout=30).run()
    page.selectbox(key="team-person").set_value("ops-1").run()
    page.radio[0].set_value("lead")
    page.checkbox[0].set_value(False)
    page.button[0].click().run()
    assert not page.exception
    assert ("POST", "/users/ops-1", {"role": "lead", "active": False}) in fake.calls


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


def test_a_link_opens_an_incident_too_old_for_the_picker(fake) -> None:
    fake.page_size = 1  # the picker lists only INC-5002
    page = open_app(incident="INC-5001")
    assert page.selectbox(key="incident_pick").value == "INC-5001"
    assert "was not found" not in words(page) and "Summary of r-1" in words(page)
    page.run()  # and it stays open on the next click
    assert page.selectbox(key="incident_pick").value == "INC-5001"
    page.selectbox(key="incident_pick").set_value("INC-5002").run()
    assert page.selectbox(key="incident_pick").value == "INC-5002"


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


def test_opening_an_incident_does_not_load_the_dashboard(fake) -> None:
    assert "Summary of r-1" in words(open_app(incident="INC-5001"))
    assert fake.count("GET", "/dashboard") == 0
    assert fake.count("GET", "/incidents/INC-5001/latest-run") == 1


def test_the_page_uses_the_review_limit_the_api_applies(fake) -> None:
    fake.runs["r-1"] |= {"review_threshold": 0.8}
    fake.runs["r-1"]["report"]["confidence"] = 0.7
    page = open_app(incident="INC-5001")
    assert "Low: a person must check this" in words(page)


@pytest.mark.parametrize(
    ("score", "level", "meaning"),
    [
        (0.95, "High", "it can still be wrong"),
        (0.7, "Medium", "some doubt"),
        (0.5, "Low", "person"),
    ],
)
def test_confidence_is_a_level_with_its_meaning_and_no_percentage(
    fake, score: float, level: str, meaning: str
) -> None:
    fake.runs["r-1"]["report"]["confidence"] = score
    page = open_app(incident="INC-5001")
    shown = {metric.label: metric.value for metric in page.metric}
    assert shown["How sure the assistant is"] == level
    assert f"{level}: " in words(page) and meaning in words(page)
    assert "%" not in words(page) and not page.get("progress")


def press(page: AppTest, label: str) -> None:
    """Press the button with this label."""
    next(button for button in page.button if button.label == label).click().run()
    assert not page.exception


@pytest.mark.parametrize("already_answered", [False, True])
def test_a_colleagues_review_is_shown_and_the_typed_answer_kept(fake, already_answered) -> None:
    run = fake.runs["r-1"]
    run["report"]["recommended_fix"] = [{"order": 1, "action": "Free some space", "risk": "low"}]
    if already_answered:
        run["reviews"].append(past_review("ops-3", "approved"))
        fake.run_status = "completed"
    page = open_app(incident="INC-5001")
    if already_answered:
        page.toggle(key="change-decision-r-1").set_value(True).run()
    page.radio(key="decision-r-1").set_value("corrected").run()
    note = next(area for area in page.text_area if area.label == "Note (optional)")
    note.set_value("The disk was replaced")
    cause = next(box for box in page.selectbox if box.label == "What actually caused it")
    cause.set_value("BAD_CONFIG_DEPLOY")
    page.radio(key="step-verdict-r-1-1").set_value("wrong")
    page.text_input(key="step-note-r-1-1").set_value("No space to free")
    run["reviews"].append(past_review("ops-2", "rejected", "Not the cause"))
    fake.run_status = "completed"

    press(page, "Save my correction")
    assert "Note: Not the cause" in words(page) and "Someone else checked this report" in words(
        page
    )
    assert "A person needs to check this report" not in words(page)
    assert not page.toast

    press(page, "Save my correction")  # everything typed is still there, and now it counts
    method, path, sent = [call for call in fake.calls if call[1].endswith("/review")][-1]
    assert sent == {
        "decision": "corrected",
        "corrected_category": "BAD_CONFIG_DEPLOY",
        "comments": "The disk was replaced",
        "step_verdicts": [{"order": 1, "verdict": "wrong", "note": "No space to free"}],
        "reviews_seen": len(run["reviews"]) - 1,
    }
    assert "Someone else checked this report" not in words(page)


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
