"""The Evidence, Review and Dashboard screens, drawn by Streamlit's test runner with a fake API."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from rca.services import dashboard as figures

LOAD_S = 30  # the first page of a test session loads pandas, which can take seconds
SEEN = "2026-12-17T10:00:00Z"
MARKUP = "**bold** <script>alert(1)</script> [link](http://example.com)"
REPORT = {
    "root_cause_category": "DISK_FULL",
    "origin_service": None,
    "recommended_fix": [
        {"order": 1, "action": "Free some space"},
        {"order": 2, "action": "Restart"},
    ],
}


class _Response:
    """Just enough of an httpx response for the UI."""

    def __init__(self, status_code: int, body: Any) -> None:
        """A response with this status and JSON body."""
        self.status_code = status_code
        self.headers: dict[str, str] = {}
        self._body = body

    def json(self) -> Any:
        """The JSON body."""
        return self._body


def tables(page: AppTest) -> list[list[dict]]:
    """The rows of every table on the page."""
    return [table.value.to_dict("records") for table in page.dataframe]


def incident_rows(page: AppTest) -> list[dict]:
    """The dashboard's list of incidents."""
    return next(rows for rows in tables(page) if rows and "Incident" in rows[0])


def texts(page: AppTest) -> str:
    """All plain text and captions on the page."""
    return "\n".join(item.value for item in [*page.text, *page.caption])


# ------------------------------------------------------------------ evidence
def _evidence_page(run: dict) -> None:
    """The Evidence tab for one run."""
    from rca.ui import evidence_view

    evidence_view.render(run)


def evidence(monkeypatch, run: dict, response: _Response | None = None) -> AppTest:
    """The drawn Evidence tab; `response` answers its one API call."""
    import rca.ui.evidence_view as evidence_view

    monkeypatch.setattr(evidence_view, "api", lambda *_, **__: response)
    page = AppTest.from_function(_evidence_page, args=(run,), default_timeout=LOAD_S).run()
    assert not page.exception
    return page


def log_reference(message: str, ts: str = SEEN) -> dict:
    """What the API says about one cited log line."""
    return {
        "kind": "log",
        "ts": ts,
        "service": "payment-service",
        "level": "ERROR",
        "code": None,
        "message": message,
    }


def test_evidence_shows_log_lines_in_time_order_as_plain_table_text(monkeypatch) -> None:
    references = {
        "log:2": log_reference("second", "2026-12-17T10:05:00Z"),
        "log:1": log_reference(MARKUP),
    }
    page = evidence(monkeypatch, {"run_id": "r", "references": references, "steps": []})
    rows = tables(page)[0]
    assert [row["Line"] for row in rows] == ["log:1", "log:2"]
    assert rows[0]["Message"] == MARKUP  # untrusted text stays in the table
    assert all(MARKUP not in item.value for item in page.markdown)
    assert "does not point to any known problem" in texts(page)


def test_evidence_without_references_says_so(monkeypatch) -> None:
    page = evidence(monkeypatch, {"run_id": "r", "steps": [{"output": None}]})
    assert tables(page) == []
    assert "does not point to any log lines" in texts(page)


def test_evidence_lists_only_the_lines_hidden_from_the_model(monkeypatch) -> None:
    run = {"run_id": "r", "steps": [{"output": {"log_findings": {"injection_flags": 1}}}]}
    lines = [
        {"log_id": 1, "message": "ordinary", "quarantined": False},
        {"log_id": 2, "message": MARKUP, "quarantined": True},
    ]
    page = evidence(monkeypatch, run, _Response(200, lines))
    assert tables(page) == [[{"Log id": 2, "Message": MARKUP}]]
    failed = evidence(monkeypatch, run, _Response(503, {"error": "busy"}))
    assert "could not be loaded" in texts(failed)


# ------------------------------------------------------------------ review
def _review_page(run: dict) -> None:
    """The Review tab for one run."""
    import streamlit as st

    from rca.ui import review_view

    updated = review_view.render(run)
    if updated:
        st.text(f"saved {updated['status']}")


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, str, dict]]:
    """Accept reviews and record what was sent."""
    import rca.ui.review_view as review_view

    calls: list[tuple[str, str, dict]] = []

    def api(method: str, path: str, json: dict) -> _Response:
        calls.append((method, path, json))
        return _Response(200, {"status": "completed"})

    monkeypatch.setattr(review_view, "api", api)
    return calls


def review(**run: Any) -> AppTest:
    """The drawn Review tab of a run that waits for review."""
    base = {"run_id": "r1", "status": "awaiting_review", "report": REPORT, "reviews": []}
    page = AppTest.from_function(_review_page, args=(base | run,), default_timeout=LOAD_S).run()
    assert not page.exception
    return page


def test_approving_sends_the_decision_and_judged_steps(sent) -> None:
    page = review()
    page.radio(key="step-verdict-r1-1").set_value("good")
    page.button[0].click().run()
    assert sent == [
        (
            "POST",
            "/runs/r1/review",
            {
                "decision": "approved",
                "comments": None,
                "step_verdicts": [{"order": 1, "verdict": "good", "note": None}],
                "reviews_seen": 0,
            },
        )
    ]
    assert "saved completed" in texts(page)


def test_a_correction_must_change_something_and_sends_only_the_change(sent) -> None:
    page = review()
    page.radio(key="decision-r1").set_value("corrected").run()
    page.button[0].click().run()
    assert sent == [] and "Pick a different cause" in page.error[0].value

    page.selectbox[0].set_value("DNS_FAILURE")
    page.button[0].click().run()
    assert sent[0][2]["corrected_category"] == "DNS_FAILURE"
    assert "corrected_origin" not in sent[0][2]


def test_a_review_that_is_not_saved_shows_the_error(monkeypatch) -> None:
    import rca.ui.review_view as review_view

    refused = _Response(409, {"error": "run r1 is completed"})
    monkeypatch.setattr(review_view, "api", lambda *_, **__: refused)
    page = review()
    page.button[0].click().run()
    assert "run r1 is completed" in page.error[0].value
    assert "saved" not in texts(page)


def _two_reports_page(report: dict) -> None:
    """The Review tab of the run chosen above it, as when moving between incidents."""
    import streamlit as st

    from rca.ui import review_view

    run_id = st.radio("run", ["r1", "r2"], key="run")
    run = {"run_id": run_id, "status": "awaiting_review", "report": report, "reviews": []}
    review_view.render(run)


def test_answers_left_after_a_failed_save_do_not_move_to_another_report(monkeypatch) -> None:
    import rca.ui.review_view as review_view

    sent = []

    def api(method: str, path: str, json: dict) -> _Response:
        sent.append((path, json))
        return _Response(503, {"error": "busy"})

    monkeypatch.setattr(review_view, "api", api)
    page = AppTest.from_function(_two_reports_page, args=(REPORT,), default_timeout=LOAD_S).run()
    page.radio(key="step-verdict-r1-1").set_value("wrong")
    page.text_input(key="step-note-r1-1").set_value("about r1")
    page.text_area[0].set_value("about r1")
    page.button[0].click().run()
    page.radio(key="run").set_value("r2").run()
    page.button[0].click().run()
    assert not page.exception
    assert [path for path, _ in sent] == ["/runs/r1/review", "/runs/r2/review"]
    assert sent[0][1]["step_verdicts"] and sent[0][1]["comments"] == "about r1"
    assert sent[1][1]["step_verdicts"] == [] and sent[1][1]["comments"] is None


def test_a_reviewed_run_asks_before_it_shows_the_form_again(sent) -> None:
    past = {"decision": "approved", "reviewer": "Ops 2", "reviewed_at": SEEN, "comments": MARKUP}
    page = review(status="completed", reviews=[past])
    assert "Marked as right by Ops 2" in texts(page) and MARKUP in texts(page)
    assert not page.button
    page.toggle[0].set_value(True).run()
    assert len(page.button) == 1
    page.button[0].click().run()
    assert sent[0][2]["reviews_seen"] == 1  # the API refuses it if there are more by now


def test_a_failed_run_cannot_be_reviewed(sent) -> None:
    assert not review(status="failed").button


# ------------------------------------------------------------------ learned fixes
def _learned_page() -> None:
    """The Learned fixes page."""
    from rca.ui import learned_view

    learned_view.render_page(can_decide=True)


def _drafts_page(can_decide: bool) -> None:
    """The Learned fixes page of a lead or a member."""
    from rca.ui import learned_view

    learned_view.render_page(can_decide)


def drafts_api(drafts: list[dict]) -> Callable[..., _Response]:
    """GET /kb-drafts and the decision on a draft, over this list, as the API answers them."""

    def api(method: str, path: str, params: dict | None = None, json: dict | None = None) -> Any:
        """One status and page of the list, or a decided draft."""
        if method == "POST":
            draft = next(d for d in drafts if str(d["draft_id"]) == path.split("/")[2])
            states = {"approve": "approved", "reject": "rejected", "withdraw": "withdrawn"}
            draft["status"] = states[json["decision"]]
            if draft["status"] == "withdrawn":
                draft |= {"withdrawn_by": "lead-1", "withdrawn_at": SEEN}
            return _Response(200, draft)
        params = params or {}
        wanted = {key: value for key, value in params.items() if key in ("status", "incident_id")}
        found = [d for d in drafts if all(d[key] == value for key, value in wanted.items())]
        start = params.get("offset", 0)
        answer = _Response(200, found[start : start + params.get("limit", 100)])
        answer.headers["x-total-count"] = str(len(found))
        return answer

    return api


def waiting_drafts(count: int) -> list[dict]:
    """Drafts waiting for approval, newest first; draft 1 is the oldest."""
    base = {"incident_id": "INC-5001", "status": "draft", "created_by": "ops-2", "created_at": SEEN}
    return [base | {"draft_id": n, "title": f"Fix {n}"} for n in range(count, 0, -1)]


def test_the_oldest_waiting_fix_can_be_reached_and_approved(monkeypatch) -> None:
    import rca.ui.learned_view as learned_view

    drafts = waiting_drafts(learned_view.PAGE_SIZE + 1)
    monkeypatch.setattr(learned_view, "api", drafts_api(drafts))
    page = AppTest.from_function(_drafts_page, args=(True,), default_timeout=LOAD_S).run()
    assert page.subheader[0].value == f"Waiting for approval ({len(drafts)})"
    assert "Fix 1  (INC-5001)" not in [text.value for text in page.text]
    page.pagination[0].set_value(2).run()
    assert "Fix 1  (INC-5001)" in [text.value for text in page.text]
    page.button(key="approve-1").click().run()
    assert not page.exception
    assert drafts[-1]["status"] == "approved"
    # The second page is gone, so the first one is shown and not an empty one.
    assert "Fix 2  (INC-5001)" in [text.value for text in page.text] and not page.pagination


@pytest.mark.parametrize("lead", [True, False])
def test_a_lead_can_withdraw_a_published_fix(monkeypatch, lead: bool) -> None:
    import rca.ui.learned_view as learned_view

    decided = {"decided_by": "lead-2", "decided_at": SEEN, "published_doc_id": "LRN-0001"}
    drafts = [waiting_drafts(1)[0] | {"status": "published"} | decided]
    monkeypatch.setattr(learned_view, "api", drafts_api(drafts))
    page = AppTest.from_function(_drafts_page, args=(lead,), default_timeout=LOAD_S).run()
    assert any(r"approved by lead\-2" in caption.value for caption in page.caption)
    assert [button.key for button in page.button] == (["withdraw-1"] if lead else [])
    if lead:
        page.button(key="withdraw-1").click().run()
        assert not page.exception and drafts[0]["status"] == "withdrawn"
        assert "Withdrawn" in page.subheader[0].value and not page.button
        assert any(r"withdrawn by lead\-1" in caption.value for caption in page.caption)


def test_a_draft_shows_its_web_pages_and_the_version_it_replaces(monkeypatch) -> None:
    import rca.ui.learned_view as learned_view

    urls = ["https://example.org/a", "javascript:alert(1)"]
    extra = {"incident_id": None, "replaces_doc_id": "RB-MQ-01", "source_urls": urls}
    answer = drafts_api([waiting_drafts(1)[0] | extra])
    document = {"title": "Old title", "sections": {"Resolution": "1. Old step. 2. Next."}}
    monkeypatch.setattr(
        learned_view,
        "api",
        lambda method, path, **rest: (
            _Response(200, document)
            if path == "/kb-documents/RB-MQ-01"
            else answer(method, path, **rest)
        ),
    )
    page = AppTest.from_function(_learned_page, default_timeout=LOAD_S).run()
    assert "Fix 1  (new version of RB-MQ-01)" in texts(page)
    assert [item.proto.url for item in page.get("link_button")] == urls[:1]
    assert "Old step" not in texts(page)
    page.toggle(key="current-1").set_value(True).run()
    assert not page.exception and "1. Old step.\n2. Next." in texts(page)


def _offer_page() -> None:
    """The box under a fixed incident."""
    from rca.ui import learned_view

    learned_view.offer({"incident_id": "INC-5002", "title": "Disk full"}, None, [])


def test_a_fixed_incident_finds_its_own_draft_behind_many_newer_ones(monkeypatch) -> None:
    import rca.ui.learned_view as learned_view

    own = waiting_drafts(1)[0] | {"incident_id": "INC-5002", "draft_id": 999}
    monkeypatch.setattr(learned_view, "api", drafts_api([*waiting_drafts(150), own]))
    page = AppTest.from_function(_offer_page, default_timeout=LOAD_S).run()
    assert not page.exception
    assert "waiting for approval" in texts(page) and not page.expander


@pytest.mark.parametrize(("lead", "buttons"), [(True, ["Approve", "Reject"]), (False, [])])
def test_only_a_lead_can_decide_on_a_waiting_fix(monkeypatch, lead: bool, buttons) -> None:
    import rca.ui.learned_view as learned_view

    draft = {
        "draft_id": 1,
        "incident_id": "INC-5001",
        "title": "Disk full",
        "status": "draft",
        "created_by": "ops-2",
        "created_at": SEEN,
    }
    monkeypatch.setattr(learned_view, "api", drafts_api([draft]))
    page = AppTest.from_function(_drafts_page, args=(lead,), default_timeout=LOAD_S).run()
    assert not page.exception
    assert [button.label for button in page.button] == buttons


@pytest.mark.parametrize("lead", [True, False])
def test_a_lead_can_still_reject_an_approved_fix(monkeypatch, lead: bool) -> None:
    import rca.ui.learned_view as learned_view

    drafts = [waiting_drafts(1)[0] | {"status": "approved"}]
    monkeypatch.setattr(learned_view, "api", drafts_api(drafts))
    page = AppTest.from_function(_drafts_page, args=(lead,), default_timeout=LOAD_S).run()
    assert [button.label for button in page.button] == (["Reject"] if lead else [])
    if lead:
        page.button(key="reject-1").click().run()
        assert not page.exception and drafts[0]["status"] == "rejected"


def test_without_learned_fixes_the_page_says_where_they_come_from(monkeypatch) -> None:
    import rca.ui.learned_view as learned_view

    monkeypatch.setattr(learned_view, "api", drafts_api([]))
    page = AppTest.from_function(_learned_page, default_timeout=LOAD_S).run()
    assert page.subheader[0].value == "No learned fixes yet" and not page.exception


def test_an_approved_fix_shows_no_command_to_run(monkeypatch) -> None:
    import rca.ui.learned_view as learned_view

    draft = {
        "draft_id": 1,
        "incident_id": "INC-5001",
        "title": "Disk full",
        "status": "approved",
        "created_by": "Ops 2",
        "created_at": SEEN,
    }
    monkeypatch.setattr(learned_view, "api", drafts_api([draft]))
    page = AppTest.from_function(_learned_page, default_timeout=LOAD_S).run()
    assert not page.exception
    assert not page.code and "docker" not in texts(page)
    assert "not in the knowledge base yet" in texts(page)


# ------------------------------------------------------------------ dashboard
def _dashboard_page() -> None:
    """The dashboard, as the app draws it."""
    from rca.ui import dashboard

    dashboard.render()


def incident(number: int, severity: str, status: str, **extra: Any) -> dict:
    """One row as the database returns it for the dashboard."""
    reported = datetime(2026, 12, number, 10, tzinfo=UTC)
    base = {
        "incident_id": f"INC-500{number}",
        "title": MARKUP,
        "severity": severity,
        "reported_at": reported,
        "incident_status": status,
        "status_changed_at": reported + timedelta(hours=3),
    }
    return base | extra


def dashboard_body(rows: list[dict]) -> dict:
    """What GET /dashboard answers for these rows, built by the code the API uses."""
    body = figures.summarize(rows, [figures.incident_status(row) for row in rows])
    body["trend"] = figures.trend(body["incidents"], "day")
    body["review_threshold"] = 0.6
    return json.loads(json.dumps(body, default=lambda moment: moment.isoformat()))


def drawn_dashboard(monkeypatch, response: _Response | None) -> AppTest:
    """The dashboard as drawn for this API answer."""
    import rca.ui.dashboard as dashboard

    monkeypatch.setattr(dashboard, "api", lambda *_, **__: response)
    page = AppTest.from_function(_dashboard_page, default_timeout=LOAD_S).run()
    assert not page.exception
    return page


def tiles(page: AppTest) -> list[str]:
    """The words on the figures at the top of the dashboard."""
    return [button.label for button in page.button if (button.key or "").startswith("tile-")]


def test_pressing_a_figure_filters_the_list_until_it_is_pressed_again(monkeypatch) -> None:
    rows = [
        incident(1, "SEV1", "open", assigned_to="ops-1"),
        incident(2, "SEV1", "resolved"),
        incident(3, "SEV2", "in_progress", run_status="awaiting_review"),
    ]
    page = drawn_dashboard(monkeypatch, _Response(200, dashboard_body(rows)))
    for figure, expected in (
        ("open", ["INC-5001", "INC-5003"]),
        ("critical", ["INC-5001"]),
        ("review", ["INC-5003"]),
        ("unassigned", ["INC-5003"]),
        ("fixed", ["INC-5002"]),
    ):
        page.button(key=f"tile-{figure}").click().run()
        assert [row["Incident"] for row in incident_rows(page)] == expected
        assert page.button(key=f"tile-{figure}").label.startswith(f"**{len(expected)}**")
    page.button(key="tile-fixed").click().run()
    assert not page.exception and len(incident_rows(page)) == 3


def test_the_dashboard_shows_the_counts_and_every_incident(monkeypatch) -> None:
    rows = [
        incident(1, "SEV1", "open"),
        incident(2, "SEV2", "resolved", run_status="completed", root_cause_category="DISK_FULL"),
        incident(
            3,
            "SEV2",
            "in_progress",
            run_status="awaiting_review",
            confidence=0.4,
            assigned_to="ops-1",
        ),
    ]
    page = drawn_dashboard(monkeypatch, _Response(200, dashboard_body(rows)))
    assert tiles(page) == [
        "**2** Open",
        "**1** Critical open",
        "**1** Reports to check",
        "**1** Unassigned",
        "**1** Fixed",
    ]
    numbers = {row["Severity"]: row for row in tables(page)[1]}
    high = numbers["High (SEV2)"]
    assert (high["Fixed"], high["Being worked on"], high["Total"]) == (1, 1, 2)
    assert (high["Report needs checking"], numbers["Critical (SEV1)"]["Total"]) == (1, 1)
    listed = incident_rows(page)
    assert [row["Incident"] for row in listed] == ["INC-5001", "INC-5002", "INC-5003"]
    assert listed[0]["Title"] == MARKUP  # ticket text stays in the table
    assert [row["How sure"] for row in listed] == ["", "", "Low"]
    assert all(MARKUP not in item.value for item in page.markdown)


def test_a_long_incident_list_has_pages_newest_first(monkeypatch) -> None:
    import rca.ui.dashboard as dashboard

    asked = []

    def api(method: str, path: str, params: dict) -> _Response:
        asked.append(params)
        number = 3 - params["offset"] // params["limit"]
        return _Response(200, dashboard_body([incident(number, "SEV1", "open")]) | {"total": 1200})

    monkeypatch.setattr(dashboard, "api", api)
    page = AppTest.from_function(_dashboard_page, default_timeout=LOAD_S).run()
    assert asked[-1]["newest_first"] and asked[-1]["offset"] == 0
    pages = page.pagination(key="dashboard_page")
    assert pages.num_pages == 3 and "**1** Unassigned on this page" in tiles(page)
    pages.set_value(3).run()
    assert not page.exception
    assert asked[-1]["offset"] == 2 * asked[-1]["limit"]
    assert [row["Incident"] for row in incident_rows(page)] == ["INC-5001"]


def test_a_short_incident_list_has_no_page_choice(monkeypatch) -> None:
    page = drawn_dashboard(
        monkeypatch, _Response(200, dashboard_body([incident(1, "SEV1", "open")]))
    )
    assert not page.pagination


def test_the_incident_list_can_be_filtered(monkeypatch) -> None:
    rows = [incident(1, "SEV1", "open"), incident(2, "SEV2", "resolved")]
    page = drawn_dashboard(monkeypatch, _Response(200, dashboard_body(rows)))
    assert incident_rows(page)[0]["Severity"] == "Critical (SEV1)"
    fixed = next(box for box in page.multiselect if box.label == "Fixed?")
    fixed.set_value(["resolved"]).run()
    assert [row["Incident"] for row in incident_rows(page)] == ["INC-5002"]


def _dashboard_page_with_a_ticked_row() -> None:
    """The dashboard, saying which incident it hands over for the ticked row."""
    import streamlit as st

    from rca.ui import dashboard

    dashboard.render(lambda item: st.text(f"picked {item['incident_id']}"))


def test_the_ticked_row_is_handed_over(monkeypatch) -> None:
    import rca.ui.dashboard as dashboard

    body = dashboard_body([incident(1, "SEV1", "open"), incident(2, "SEV2", "open")])
    monkeypatch.setattr(dashboard, "api", lambda *_, **__: _Response(200, body))
    page = AppTest.from_function(_dashboard_page_with_a_ticked_row, default_timeout=LOAD_S).run()
    assert "picked" not in texts(page)
    monkeypatch.setattr(dashboard, "picked_incident", lambda *_: "INC-5002")
    page.run()
    assert not page.exception and "picked INC-5002" in texts(page)


def test_a_picked_row_names_its_incident(monkeypatch) -> None:
    import rca.ui.dashboard as dashboard

    shown = [{"Incident": "INC-5001"}, {"Incident": "INC-5002"}]
    assert dashboard.picked_incident(shown, [1]) == "INC-5002"
    assert dashboard.picked_incident(shown, []) is None
    assert dashboard.picked_incident(shown, [7]) is None  # the list got shorter meanwhile


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (_Response(200, {"total": 0}), "There are no incidents for you yet"),
        (_Response(503, {"error": "the database is busy"}), "the database is busy"),
        (None, "is not answering"),
    ],
)
def test_the_dashboard_explains_when_there_is_nothing_to_show(
    monkeypatch, response, expected
) -> None:
    page = drawn_dashboard(monkeypatch, response)
    assert expected in "".join(item.value for item in [*page.info, *page.error])
    assert not tiles(page)
