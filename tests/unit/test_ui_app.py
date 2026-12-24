"""The whole app, drawn by Streamlit's test runner against a fake API: opening saved reports,
links to an incident, the new-incident form and the words on the page."""

from copy import deepcopy
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

import rca.ui.streamlit_app as app_file
from rca.ui import (
    agents,
    api_client,
    dashboard,
    evidence_view,
    health,
    incident,
    incidents_view,
    kb_view,
    learned_view,
    paste_view,
    review_view,
    status_view,
    team_view,
    web_view,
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
        self.quota: dict = {}
        self.pasted: list[dict] = []
        self.file_answer: dict = {}  # what the API says about a file besides its lines
        self.draft_code = 201  # the answer to saving a web solution as a draft
        self.documents = [
            {
                "doc_id": doc_id,
                "title": title,
                "category": None,
                "services": [],
                "error_codes": [],
                "sections": sections,
            }
            for doc_id, title, sections in (
                ("DOC-001", "About the app", {"Overview": "What it is"}),
                (
                    "RB-MQ-01",
                    "Consumer <b>lag</b>",
                    {
                        "Symptoms": "Late mail",
                        "Root cause": "Few consumers",
                        "Resolution": "1. Add some. 2. Restart one.",
                        "Escalation": "Call someone",
                    },
                ),
            )
        ]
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
        if path == "/quota":
            return _Response(200, self.quota)
        if path == "/incidents":
            params = params or {}
            start = params.get("offset", 0)
            found = [
                item
                for item in self.incidents
                if not params.get("assigned_to_me")
                or item.get("assigned_to") == self.user["username"]
            ]
            if params.get("newest_first"):
                found = found[::-1]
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
        if path.endswith("/logs"):
            line = {"ts": SEEN, "service": json["service"], "level": "ERROR", "error_code": None}
            if json.get("save"):
                self.pasted = [{"paste_id": 7, "lines": 2, "pasted_by": "ops-1", "pasted_at": SEEN}]
            return _Response(
                200,
                {
                    "lines": 2,
                    "masked": 1,
                    "without_time": 1,
                    "outside_window": 1,
                    "window_start": SEEN,
                    "window_end": SEEN,
                    "preview": [line | {"message": "failed <b>"}],
                    "skipped": 0,
                    "unknown_systems": [],
                    **self.file_answer,
                },
            )
        if method == "DELETE" and "/logs/" in path:
            self.pasted = []
            return _Response(204, None)
        if (method, path) == ("POST", "/analyze"):
            return _Response(202, {"run_id": "r-1"})
        if path.startswith("/incidents/"):
            wanted = path.split("/")[2]
            found = next((i for i in self.incidents if i["incident_id"] == wanted), None)
            return (
                _Response(200, found | {"pasted_logs": self.pasted})
                if found
                else _Response(404, {"error": "not found"})
            )
        if path.endswith("/review"):
            run = self.runs[path.split("/")[2]]
            if json["reviews_seen"] != len(run["reviews"]):
                return _Response(409, {"error": "someone else reviewed this report"})
            run["reviews"].append(past_review(self.user["username"], json["decision"]))
            self.run_status = "completed"
            return _Response(200, run | {"status": self.run_status})
        if path.endswith("/web-suggestion/decision"):
            run = self.runs[path.split("/")[2]]
            run["web_suggestion"] |= json | {"decided_by": "ops-1", "decided_at": SEEN}
            return _Response(200, run | {"status": self.run_status})
        if path.endswith("/web-suggestion/kb-draft"):
            return _Response(self.draft_code, {"error": "no"})
        if path.endswith("/status"):
            return _Response(200, {})
        if path == "/kb-drafts":
            return _Response(200, [], {"x-total-count": "0"})
        if (method, path) == ("POST", "/kb-documents"):
            return _Response(201, json)
        if path == "/kb-documents":
            found = [d for d in self.documents if (params or {}).get("text", "") in d["title"]]
            return _Response(200, found, {"x-total-count": str(len(found))})
        if path.startswith("/kb-documents/"):
            wanted = path.split("/")[2]
            return _Response(200, next(d for d in self.documents if d["doc_id"] == wanted))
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
    screens = (dashboard, evidence_view, incident, learned_view, status_view, team_view)
    screens += (api_client, health, incidents_view, kb_view, paste_view, web_view)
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


def listed(page: AppTest) -> list[str]:
    """The incidents in the list, in order."""
    keys = [button.key or "" for button in page.button]
    return [key.removeprefix("row-open-") for key in keys if key.startswith("row-open-")]


def choose(page: AppTest, incident_id: str) -> None:
    """Open an incident from the list, going back to the list first if needed."""
    if not listed(page):
        press(page, "All incidents")
    page.button(key=f"row-open-{incident_id}").click().run()
    assert not page.exception


def words(page: AppTest) -> str:
    """All plain text, captions and errors on the page."""
    return "\n".join(item.value for item in [*page.text, *page.caption, *page.error, *page.warning])


def logs_step(page: AppTest, incident_id: str) -> None:
    """Open the step for an incident's logs, as the page does after creating one with logs."""
    page.session_state[incidents_view.LOGS_KEY] = incident_id
    page.run()
    assert not page.exception


def test_a_row_offers_investigate_and_no_logs(fake) -> None:
    page = open_app()
    assert not page.menu_button and "Add logs" not in [b.label for b in page.button]
    page.button(key="row-investigate-INC-5001").click().run()
    assert not page.exception and page.title[0].value == "INC-5001"


def test_coming_back_to_an_incident_shows_its_newest_report(fake) -> None:
    page = open_app()
    choose(page, "INC-5001")
    assert "Summary of r-1" in words(page)
    fake.runs["r-2"] = saved_run("r-2", "INC-5001")  # a colleague analyzed it meanwhile
    press(page, "All incidents")
    choose(page, "INC-5001")
    assert "Summary of r-2" in words(page) and "Summary of r-1" not in words(page)


def test_logs_left_unsaved_are_offered_again_until_saved_or_dropped(fake) -> None:
    unsaved = "The logs you gave with INC-5009 are not saved yet."
    page = open_app()
    press(page, "Create incident")
    page.multiselect(key="new-affected-0").set_value(["api-gateway"])
    page.text_area(key="new-0-text").set_value("ERROR failed")
    fill(page, "5009", "VPN down", "Nobody can connect")
    press(page, "All incidents")
    assert unsaved in words(page)
    press(page, "Check and save")
    assert page.title[0].value == "Logs for INC-5009"
    press(page, "Save and analyze")
    assert fake.pasted
    press(page, "All incidents")
    assert unsaved not in words(page)

    press(page, "Create incident")
    page.text_area(key="new-1-text").set_value("ERROR failed")
    page.text_input(key="new-number-1").set_value("5010")
    page.text_input(key="new-title-1").set_value("Wi-Fi down")
    page.text_area(key="new-symptom-1").set_value("Nobody can connect")
    press(page, "Create incident")
    press(page, "All incidents")
    press(page, "Drop them")
    assert "not saved yet" not in words(page)


# ------------------------------------------------------------------ who is signed in
def test_without_a_session_the_page_shows_only_the_way_to_sign_in(fake) -> None:
    fake.user = None
    page = open_app()
    assert "signed out" in page.subheader[0].value and "/sign-in" in page.markdown[-1].value
    assert [path for _, path, _ in fake.calls] == ["/me"]  # nothing else is asked for


def test_the_investigate_page_ends_with_is_it_fixed_and_does_not_assign(fake) -> None:
    page = open_app(incident="INC-5001")
    assert not [b.label for b in page.button if b.label.startswith("Assign")]
    assert fake.count("GET", "/users") == 0
    shown = [item.value for item in page.main if getattr(item, "value", None)]
    assert shown.index("Is it fixed?") > shown.index("Summary of r-1")
    without_report = open_app(incident="INC-5002")
    assert "Is it fixed?" in [heading.value for heading in without_report.subheader]
    assert "Signed in as ops" in words(page).replace("\\", "")


@pytest.mark.parametrize(
    ("db", "message"), [(False, "database is not answering"), (True, "Another copy of the app")]
)
def test_an_unhealthy_server_is_explained_and_nothing_else_is_asked(fake, db, message) -> None:
    fake.health = _Response(503, {"status": "degraded", "db": db, "llm": False})
    page = open_app(incident="INC-5001")
    assert message in words(page)
    assert fake.count("GET", "/incidents") == 0


@pytest.mark.parametrize(("second", "used_up"), [(120, False), (0, True)])
def test_the_ai_allowance_is_used_up_only_when_every_model_is(fake, second, used_up) -> None:
    fake.health = _Response(200, {"status": "ok", "db": True, "llm": True})
    fake.quota = {"left": {"m-default": 0, "m-fallback": second}, "resets_at": SEEN}
    shown = words(open_app(incident="INC-5002"))
    assert f"{second} AI requests left today" in shown
    assert ("allowance is used up" in shown) is used_up


def test_a_report_written_after_a_switch_says_why(fake) -> None:
    switch = {"from_model": "m-default", "to_model": "m-fallback", "reason": "timeout"}
    step = {"agent": "solution", "output": {"model_switches": [switch]}, "error": None}
    counts = {"status": "ok", "llm_calls": 1, "tokens_in": 1, "tokens_out": 1, "duration_ms": 1}
    fake.runs["r-1"] |= {"used_fallback": True, "steps": [step | counts | {"tool_calls": []}]}
    page = open_app(incident="INC-5001")
    assert "A backup AI model wrote part of this report." in [box.value for box in page.info]
    assert "m-default took too long to answer; m-fallback was asked next" in words(page)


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


def test_a_new_member_is_told_how_to_start(fake) -> None:
    fake.incidents = []
    page = open_app()
    assert "Create one above" in page.info[0].value
    press(page, "Create incident")
    assert page.text_input(key="new-number-0").value == ""
    press(page, "Cancel")
    assert "Incident number" not in [box.label for box in page.text_input]


def _assignment_page() -> None:
    """The assignment controls of INC-5001, as the dashboard shows them for a ticked row."""
    from rca.ui import team_view

    user = team_view.signed_in()
    team_view.assignment(team_view.api("GET", "/incidents/INC-5001").json(), user)


@pytest.mark.parametrize("role", ["member", "lead"])
def test_members_and_leads_assign_an_incident(fake, role: str) -> None:
    fake.user = {"username": "ops-1", "role": role}
    page = AppTest.from_function(_assignment_page, default_timeout=30).run()
    page.selectbox(key="assign-INC-5001-None").set_value("lead-1").run()
    press(page, "Assign")
    assert ("POST", "/incidents/INC-5001/assign", {"assigned_to": "lead-1"}) in fake.calls
    assert page.selectbox(key="assign-INC-5001-lead-1").value == "lead-1"
    press(page, "Assign to me")
    assert page.selectbox(key="assign-INC-5001-ops-1").value == "ops-1"
    assert "Assign to me" not in [button.label for button in page.button]


@pytest.mark.parametrize("role", ["member", "lead"])
def test_an_incident_can_be_taken_from_the_list(fake, role: str) -> None:
    fake.user = {"username": "ops-1", "role": role}
    page = open_app()
    page.button(key="row-mine-INC-5001").click().run()
    assert ("POST", "/incidents/INC-5001/assign", {"assigned_to": "ops-1"}) in fake.calls
    assert "You" in [caption.value for caption in page.caption]
    assert "row-mine-INC-5001" not in [button.key for button in page.button]


def test_the_list_is_searched_by_number_and_title_and_shown_in_pages(fake) -> None:
    fake.incidents = [ticket(1) | {"incident_id": f"INC-{5000 + n}"} for n in range(25)]
    fake.incidents[3]["title"] = "Printer <b>jams</b>"
    page = open_app()
    assert listed(page)[0] == "INC-5024" and len(listed(page)) == 15
    page.pagination(key="incidents-page-False-").set_value(2).run()
    assert listed(page) == [f"INC-{n}" for n in range(5009, 4999, -1)]
    del fake.incidents[10:]  # the list gets shorter while its second page is open
    page.run()
    assert not page.exception and len(listed(page)) == 10 and not page.pagination
    fake.incidents += [ticket(1) | {"incident_id": f"INC-{5010 + n}"} for n in range(15)]
    page.text_input(key="incident-search").set_value(" printer").run()
    assert listed(page) == ["INC-5003"]
    page.text_input(key="incident-search").set_value("5011").run()
    assert listed(page) == ["INC-5011"]
    page.text_input(key="incident-search").set_value("nothing").run()
    assert "No incident matches" in words(page) and listed(page) == []


def new_labels(page: AppTest) -> list[str]:
    """The buttons that open newly assigned incidents."""
    return [button.label for button in page.sidebar.button if (button.key or "")[:4] == "new-"]


def test_new_assignments_are_listed_until_they_are_opened(fake) -> None:
    fake.new = [
        {"incident_id": f"INC-500{n}", "title": f"Title {n}", "assigned_by": "lead-1"}
        for n in (2, 1)
    ]
    page = open_app(incident="INC-5002")
    assert "assigned this incident to you" in page.main.info[0].value
    assert "1 new incident assigned" in page.sidebar.info[0].value
    assert len(new_labels(page)) == 1 and "5001" in new_labels(page)[0]
    page.button(key="new-INC-5001").click().run()
    assert not page.exception
    assert page.title[0].value == "INC-5001"
    assert "assigned this incident to you" in page.main.info[0].value
    assert new_labels(page) == [] and not page.sidebar.info
    assert fake.count("POST", "/incidents/") == 2
    page.run()  # the words stay while it is open, and it is marked only once
    assert "assigned this incident to you" in page.main.info[0].value
    choose(page, "INC-5002")
    assert not page.main.info and fake.count("POST", "/incidents/") == 2


def test_the_filter_offers_only_incidents_assigned_to_this_person(fake) -> None:
    fake.incidents[0]["assigned_to"] = "ops-1"
    page = open_app()
    page.toggle(key="only_assigned_to_me").set_value(True).run()
    assert not page.exception
    assert listed(page) == ["INC-5001"]
    page.toggle(key="only_assigned_to_me").set_value(False).run()
    assert listed(page) == ["INC-5002", "INC-5001"]


def test_the_filter_can_be_turned_off_when_nothing_is_assigned(fake) -> None:
    page = open_app()
    page.toggle(key="only_assigned_to_me").set_value(True).run()
    assert not page.exception
    assert "No incidents are assigned to you" in page.info[0].value
    page.toggle(key="only_assigned_to_me").set_value(False).run()
    assert len(listed(page)) == 2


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
    assert page.button[0].disabled  # nothing changed yet
    table = page.data_editor[0].key
    edits = {1: {"Role": "Lead", "Can sign in": False}}
    page.session_state[table] = {"edited_rows": edits, "added_rows": [], "deleted_rows": []}
    page.run()
    assert "Not saved yet: ops" in words(page) and fake.count("POST", "/users/") == 0
    page.button[0].click().run()
    assert not page.exception
    sent = [call for call in fake.calls if call[0] == "POST"]
    assert sent == [("POST", "/users/ops-1", {"role": "lead", "active": False})]
    assert page.data_editor[0].key != table  # a fresh table, so the edit is not sent again


def test_an_unsaved_edit_does_not_move_to_another_account(fake, monkeypatch) -> None:
    page = AppTest.from_function(_team_page, default_timeout=30).run()
    table = page.data_editor[0].key
    account = {"role": "member", "active": True, "created_at": SEEN}
    people = [{"username": name} | account for name in ("lead-1", "new-1", "ops-1")]
    monkeypatch.setattr(team_view, "api", lambda *_, **__: _Response(200, people))
    page.run()  # someone registered meanwhile, so row 1 is another person
    assert page.data_editor[0].key != table


# ------------------------------------------------------------------ saved reports and links
def test_choosing_an_analysed_incident_opens_its_saved_report(fake) -> None:
    page = open_app()
    choose(page, "INC-5002")
    assert "Summary of r-1" not in words(page)  # it has no report
    choose(page, "INC-5001")
    assert "Summary of r-1" in words(page)
    assert "Analyze again" in [button.label for button in page.button]
    assert fake.count("POST", "/analyze") == 0  # nothing was analysed to show it
    reads = fake.count("GET", "/runs/r-1")
    page.run()
    assert fake.count("GET", "/runs/r-1") == reads  # read once, not on every click


@pytest.mark.parametrize("origin", [None, "order-service"])
def test_without_fix_steps_the_advice_names_a_start_only_if_it_is_known(fake, origin) -> None:
    fake.runs["r-1"]["report"]["origin_service"] = origin
    shown = words(open_app(incident="INC-5001"))
    assert "No steps suggested" in shown
    assert ("Start with the system where it started" in shown) == bool(origin)


def test_a_link_opens_the_incident_it_names(fake) -> None:
    page = open_app(incident="INC-5001")
    assert page.title[0].value == "INC-5001" and "Summary of r-1" in words(page)
    assert fake.count("GET", "/incidents/INC-5001") > 0
    press(page, "All incidents")  # the link does not open it again
    assert page.title[0].value == "Incidents"


def test_the_list_says_when_older_incidents_are_not_in_it(fake) -> None:
    fake.page_size = 1
    page = open_app()
    assert listed(page) == ["INC-5002"]
    assert "Only the newest 1 of 2 incidents" in words(page)


@pytest.mark.parametrize("wanted", ["INC-9999", "../users", "x" * 300])
def test_a_link_to_an_unknown_incident_says_so(fake, wanted: str) -> None:
    page = open_app(incident=wanted)
    assert "was not found" in words(page)
    assert fake.count("GET", "/incidents/..") == 0  # only a number is ever put in an address
    choose(page, "INC-5001")
    assert "Summary of r-1" in words(page)


def test_the_address_names_the_chosen_incident(fake) -> None:
    page = open_app()
    choose(page, "INC-5001")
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
    shown = {metric.label: metric.value for metric in page.metric}
    assert shown["How sure the assistant is"] == "Low"


@pytest.mark.parametrize(
    ("score", "level", "meaning"),
    [
        (0.95, "High", "it can still be wrong"),
        (0.7, "Medium", "some doubt"),
        (0.5, "Low", "Because it has doubts"),
    ],
)
def test_confidence_is_a_level_with_its_meaning_and_no_percentage(
    fake, score: float, level: str, meaning: str
) -> None:
    fake.runs["r-1"]["report"]["confidence"] = score
    page = open_app(incident="INC-5001")
    shown = {metric.label: metric.value for metric in page.metric}
    assert shown["How sure the assistant is"] == level
    assert meaning in words(page)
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


# ------------------------------------------------------------------ pasted logs
def test_pasted_text_is_checked_then_saved_and_analyzed_then_removed(fake) -> None:
    page = open_app()
    logs_step(page, "INC-5001")
    press(page, "Check")
    assert "Paste some text" in words(page) and fake.count("POST", "/incidents/INC-5001/logs") == 0

    page.text_area(key="paste-INC-5001-0-text").set_value("ERROR failed")
    page.selectbox(key="paste-service-INC-5001-0").set_value("api-gateway")
    press(page, "Check")
    shown = words(page)
    assert "2 lines read, 1 private value hidden" in shown
    assert "1 line had no time" in shown and "1 line not from" in shown
    body = {"text": "ERROR failed", "service": "api-gateway", "timezone": "Asia/Kolkata"}
    body["format"] = "text"
    assert ("POST", "/incidents/INC-5001/logs", body) in fake.calls
    assert fake.pasted == [] and fake.count("POST", "/analyze") == 0

    page.text_area(key="paste-INC-5001-0-text").set_value("ERROR other").run()
    assert "Save and analyze" not in [b.label for b in page.button]  # not the text that was checked
    press(page, "Check")
    press(page, "Save and analyze")
    sent = [call[2] for call in fake.calls if call[1].endswith("/logs")][-1]
    assert sent == body | {"text": "ERROR other", "save": True}
    assert fake.count("POST", "/analyze") == 1 and page.title[0].value == "INC-5001"

    page.run()
    assert fake.count("POST", "/analyze") == 1  # only once
    assert "2 lines added by ops-1" in words(page)
    press(page, "Remove these lines")
    assert ("DELETE", "/incidents/INC-5001/logs/7", None) in fake.calls
    assert "Lines removed" in page.toast[0].value and "2 lines added" not in words(page)
    assert "Logs added by hand" not in [box.label for box in page.expander]


def test_a_file_is_sent_with_its_columns_and_the_person_can_correct_them(fake) -> None:
    page = open_app()
    logs_step(page, "INC-5001")
    page.selectbox(key="paste-service-INC-5001-0").set_value("api-gateway")
    text = "when;what\n10:41:07;f\u00e4iled\n"  # as Excel may save it
    page.file_uploader(key="paste-INC-5001-0-file").upload("Export.CSV", text.encode("utf-16"))
    names = {"column_names": ["when", "what"]}
    fake.file_answer = names | {"lines": 0, "columns": {"time": "when"}}
    press(page, "Check")
    sent = [call[2] for call in fake.calls if call[1].endswith("/logs")]
    assert (sent[0]["text"], sent[0]["format"]) == (text, "csv") and "columns" not in sent[0]
    assert "Choose the column that holds the message" in words(page)
    assert "Save and analyze" not in [button.label for button in page.button]

    choice = {box.label: box for box in page.selectbox}
    assert choice["Time"].value == "when" and choice["Message"].value is None
    choice["Message"].set_value("what").run()
    columns = {"time": "when", "message": "what"}
    fake.file_answer = names | {"columns": columns, "skipped": 3, "unknown_systems": ["a*b"]}
    press(page, "Check")
    assert "3 rows of the file could not be read" in words(page) and "a\\*b" in words(page)
    press(page, "Save and analyze")
    sent = [call[2] for call in fake.calls if call[1].endswith("/logs")]
    assert sent[-1]["columns"] == columns and sent[-1]["save"] is True
    assert fake.count("POST", "/analyze") == 1


# ------------------------------------------------------------------ the ticket and its form
def test_the_report_time_is_shown_in_utc_too_as_tickets_often_use_it(fake) -> None:
    page = open_app(incident="INC-5002")
    [reported] = [item for item in page.caption if item.value.startswith("Reported 17 Dec")]
    assert reported.help == "17 Dec 2026, 15:30:00 IST (17 Dec, 10:00 UTC)"


def test_a_needed_review_is_said_once_with_a_button_to_the_review(fake) -> None:
    reason = "errors outside the failure chain: [x](http://evil.example) on y-1"
    fake.runs["r-1"]["review_reasons"] = [reason, "root cause unknown"]
    page = open_app(incident="INC-5001")
    assert words(page).count("needs to check this report") == 1
    shown = [item.value for item in page.text]
    assert "\u2022 The cause is not known" in shown
    assert any("[x](http://evil.example)" in text for text in shown)  # as plain text only
    assert all("evil.example" not in item.value for item in page.markdown)
    press(page, "Review report")
    assert page.session_state["tabs-r-1"] == "Check the report"
    fake.run_status = "completed"
    assert "Review report" not in [b.label for b in open_app(incident="INC-5001").button]


def test_the_ticket_text_is_shown_with_hidden_values_in_plain_words(fake) -> None:
    fake.incidents[1]["symptom"] = "Reported by <EMAIL_3fa2c1>"
    assert "Reported by [hidden email 3fa2c1]" in words(open_app(incident="INC-5002"))


def fill(page: AppTest, number: str, title: str, symptom: str) -> AppTest:
    """Fill the new-incident form, opened if needed, and send it."""
    if "Incident number" not in [box.label for box in page.text_input]:
        press(page, "Create incident")
    page.text_input(key="new-number-0").set_value(number)
    page.text_input(key="new-title-0").set_value(title)
    page.text_area(key="new-symptom-0").set_value(symptom)
    press(page, "Create incident")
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
    assert page.title[0].value == "INC-5009"  # opened, as there are no logs to check
    press(page, "All incidents")
    press(page, "Create incident")
    assert page.text_input(key="new-title-1").value == ""  # a fresh form


def test_logs_given_with_a_new_incident_are_checked_when_it_opens(fake) -> None:
    page = open_app()
    press(page, "Create incident")
    page.multiselect(key="new-affected-0").set_value(["api-gateway"])
    page.file_uploader(key="new-0-file").upload("export.csv", b"msg\nfailed")
    page.text_area(key="new-0-text").set_value("ERROR x")
    fill(page, "5009", "VPN down", "Nobody can connect")
    assert "not both" in page.error[0].value and fake.count("POST", "/incidents") == 0
    page.text_area(key="new-0-text").set_value("")
    fake.file_answer = {"column_names": ["msg"], "columns": {"message": "msg"}}
    fill(page, "5009", "VPN down", "Nobody can connect")
    assert "Given with the new incident: export.csv. Not saved yet." in words(page)
    assert "2 lines read" in words(page)
    sent = [call for call in fake.calls if call[1] == "/incidents/INC-5009/logs"]
    assert len(sent) == 1 and sent[0][2]["text"] == "msg\nfailed" and "save" not in sent[0][2]
    press(page, "Save and analyze")
    sent = [call[2] for call in fake.calls if call[1] == "/incidents/INC-5009/logs"]
    assert sent[-1]["save"] is True and fake.count("POST", "/analyze") == 1
    assert "Given with the new incident" not in words(page)


def test_logs_without_a_system_ask_for_one_and_can_be_replaced(fake) -> None:
    page = open_app()
    press(page, "Create incident")
    page.text_area(key="new-0-text").set_value("ERROR failed")
    fill(page, "5009", "VPN down", "Nobody can connect")
    assert "Choose a system for lines" in words(page)
    assert fake.count("POST", "/incidents/INC-5009/logs") == 0
    press(page, "All incidents")
    logs_step(page, "INC-5001")
    assert "Given with the new incident" not in words(page)  # they belong to the new one only
    press(page, "All incidents")
    logs_step(page, "INC-5009")  # and wait there until they are saved
    assert "Given with the new incident" in words(page)
    press(page, "Replace")
    assert page.text_area(key="paste-INC-5009-1-text").value == ""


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
    press(page, "Create incident")
    helps = [widget.help or "" for widget in [*page.selectbox, *page.text_input]]
    hints = [widget.placeholder or "" for widget in page.text_input]
    everything = " ".join([words(page), *helps, *hints])
    assert "practice" not in everything and "local-user" not in everything


def test_an_old_report_warns_about_a_fix_withdrawn_since(fake) -> None:
    fake.runs["r-1"]["withdrawn_fixes"] = [{"doc_id": "LRN-0007", "withdrawn_at": SEEN}]
    page = open_app(incident="INC-5001")
    [warning] = [item.value for item in page.warning if "LRN" in item.value]
    assert "17 Dec 2026" in warning and "Do not follow" in warning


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


def test_a_step_cut_off_by_a_crash_says_so() -> None:
    step = {"agent": "solution", "output": None, "error": "interrupted by restart"}
    finding, _ = agents._describe(step, {})
    assert finding == "was cut off"
    assert agents._describe({**step, "error": None}, {})[0] == "done"


# ------------------------------------------------------------------ solutions from the web
def web_found(**over: Any) -> dict:
    """A stored suggestion as a run carries it."""
    base = {
        "outcome": "suggested",
        "query": "no free source port",
        "cause": "The host may have <b>run out</b> of ports",
        "steps": [
            {"action": "Count connections", "risk": "low", "how": "h", "check": "c", "source": 2}
        ],
        "sources": [{"number": 2, "title": "[x](javascript:1)", "url": "https://example.org/a"}],
        "problem": "",
        "decision": None,
        "reason": None,
        "decided_by": None,
        "decided_at": None,
    }
    return base | over


def links(page: AppTest) -> list[str]:
    """The addresses of the link buttons on the page."""
    return [item.proto.url for item in page.get("link_button")]


def test_a_web_suggestion_is_accepted_and_can_be_changed(fake) -> None:
    fake.runs["r-1"]["web_suggestion"] = web_found()
    page = open_app(incident="INC-5001")
    shown = words(page)
    assert "Not confirmed" in shown and "The host may have <b>run out</b> of ports" in shown
    assert "1. Count connections [2]" in shown and links(page) == ["https://example.org/a"]
    press(page, "Accept: worth trying")
    sent = ("POST", "/runs/r-1/web-suggestion/decision", {"decision": "accepted", "reason": None})
    assert sent in fake.calls and "Accepted as worth trying by ops-1" in words(page)
    next(field for field in page.text_input if field.label == "Reason (optional)").set_value("no")
    press(page, "Reject")
    assert "Rejected by ops-1" in words(page) and "Reason: no" in words(page)
    assert "Accepted as worth trying" not in words(page)


@pytest.mark.parametrize(
    ("over", "expected"),
    [
        ({"outcome": "nothing_useful"}, "found nothing useful"),
        ({"outcome": "nothing_useful", "query": ""}, "not enough error words"),
        ({"outcome": "failed", "problem": "the web search did not answer"}, "did not answer"),
    ],
)
def test_without_a_suggestion_the_page_says_why_and_offers_no_buttons(fake, over, expected) -> None:
    fake.runs["r-1"]["web_suggestion"] = web_found(cause="", steps=[], sources=[], **over)
    page = open_app(incident="INC-5001")
    assert expected in words(page) and "Accept: worth trying" not in [b.label for b in page.button]


@pytest.mark.parametrize(
    ("ticked", "code", "said"),
    [(True, 201, "waits for a lead"), (True, 409, "was not saved"), (False, 201, None)],
)
def test_the_web_solution_that_fixed_it_is_saved_with_one_tick(fake, ticked, code, said) -> None:
    fake.runs["r-1"]["web_suggestion"] = web_found(
        decision="accepted", decided_by="ops-1", decided_at=SEEN
    )
    fake.draft_code = code
    page = open_app(incident="INC-5001")
    press(page, "Mark as fixed")
    page.checkbox[0].set_value(ticked)
    next(area for area in page.text_area if "checked it another" in area.label).set_value("done")
    press(page, "Mark as fixed")
    assert fake.count("POST", "/incidents/INC-5001/status") == 1
    assert fake.count("POST", "/runs/r-1/web-suggestion/kb-draft") == int(ticked)
    assert said is None or said in page.toast[0].value


def test_a_web_solution_nobody_accepted_has_no_tick_box(fake) -> None:
    fake.runs["r-1"]["web_suggestion"] = web_found()
    page = open_app(incident="INC-5001")
    press(page, "Mark as fixed")
    assert not page.checkbox


def knowledge_base() -> AppTest:
    """The Knowledge base page on its own."""

    def show() -> None:
        """The page."""
        from rca.ui import kb_view

        kb_view.render_page()

    page = AppTest.from_function(show, default_timeout=30).run()
    assert not page.exception
    return page


def test_a_document_is_found_and_updated(fake) -> None:
    page = knowledge_base()
    page.text_input[0].set_value("Consumer").run()
    assert "1 document" in words(page) and "DOC-001" not in words(page)
    page.toggle(key="kb-show-RB-MQ-01").set_value(True).run()
    press(page, "Update")
    assert "Kept as they are: Escalation" in words(page)
    fix = next(area for area in page.text_area if area.label == "What fixed it")
    assert fix.value == "Add some.\nRestart one."
    fix.set_value("Add two")
    press(page, "Save as a draft")
    method, path, body = next(call for call in fake.calls if call[0] == "POST")
    assert (path, body["replaces_doc_id"], body["fix"]) == ("/kb-documents", "RB-MQ-01", "Add two")
    assert body["title"] == "Consumer <b>lag</b>"
    assert "Add document" in [button.label for button in page.button]


def test_a_document_without_fix_steps_offers_no_update(fake) -> None:
    page = knowledge_base()
    page.toggle(key="kb-show-DOC-001").set_value(True).run()
    assert "cannot be updated here" in words(page)
    assert "Update" not in [button.label for button in page.button]


def test_a_new_document_needs_its_fields(fake) -> None:
    page = knowledge_base()
    press(page, "Add document")
    press(page, "Save as a draft")
    assert "Please fill in the title" in words(page) and fake.count("POST", "/kb-documents") == 0
    press(page, "All documents")
    assert "2 documents" in words(page)


def test_a_report_names_the_newer_version_of_a_document(fake) -> None:
    fix = {"doc_id": "RB-MQ-01", "withdrawn_at": SEEN, "replaced_by": "LRN-0012"}
    fake.runs["r-1"]["withdrawn_fixes"] = [fix]
    page = open_app(incident="INC-5001")
    assert "LRN" in page.info[0].value and "turned out to be wrong" not in words(page)


def test_an_unsafe_address_never_becomes_a_link(fake) -> None:
    source = {"number": 2, "title": "t", "url": "javascript:alert(1)"}
    fake.runs["r-1"]["web_suggestion"] = web_found(sources=[source])
    assert links(open_app(incident="INC-5001")) == []


def test_a_run_from_before_web_search_shows_nothing_about_it(fake) -> None:
    page = open_app(incident="INC-5001")
    assert "Suggested from the web" not in [item.value for item in page.subheader]
    fake.runs["r-1"]["web_suggestion"] = None
    assert not open_app(incident="INC-5001").exception


def test_the_learned_fix_starts_from_an_accepted_suggestion_only() -> None:
    run = saved_run("r-1", "INC-5001") | {"web_suggestion": web_found(decision="accepted")}
    run["report"]["root_cause_category"] = "UNKNOWN"
    start = learned_view.prefill(ticket(1), run, [])
    assert start["cause"].startswith("The host may have") and start["fix"] == "Count connections"
    noted = [{"to_status": "resolved", "comment": "Added ports", "verified_check": None}]
    assert learned_view.prefill(ticket(1), run, noted)["fix"] == "Added ports"
    run["web_suggestion"]["decision"] = "rejected"
    start = learned_view.prefill(ticket(1), run, [])
    assert start["cause"] == "" and start["fix"] == ""


def test_logs_can_be_added_to_an_earlier_incident(fake) -> None:
    page = open_app(incident="INC-5001")
    press(page, "Add logs")
    assert page.session_state[incidents_view.LOGS_KEY] == "INC-5001"
    page.run()
    assert page.title[0].value == "Logs for INC-5001"
    page.text_area(key="paste-INC-5001-0-text").set_value("ERROR failed")
    page.selectbox(key="paste-service-INC-5001-0").set_value("api-gateway")
    press(page, "Check")
    press(page, "Save and analyze")
    assert fake.count("POST", "/analyze") == 1 and page.title[0].value == "INC-5001"


def test_a_system_that_is_not_listed_can_be_chosen_for_an_incident_and_its_logs(fake) -> None:
    fake.incidents[0]["affected_services"] = ["unlisted-system"]
    page = open_app(incident="INC-5001")
    assert "Not listed / other" in words(page).replace("\\", "")
    open_page = open_app()
    logs_step(open_page, "INC-5001")
    system = open_page.selectbox(key="paste-service-INC-5001-0")
    assert system.value == "unlisted-system" and system.options[-1] == "Not listed / other"
    open_page.text_area(key="paste-INC-5001-0-text").set_value("ERROR failed")
    press(open_page, "Check")
    sent = next(body for _, path, body in fake.calls if path == "/incidents/INC-5001/logs")
    assert sent["service"] == "unlisted-system"
