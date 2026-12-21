"""The Evidence, Review and Dashboard screens, drawn by Streamlit's test runner with a fake API."""

import json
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
    assert [row["line"] for row in rows] == ["log:1", "log:2"]
    assert rows[0]["message"] == MARKUP  # untrusted text stays in the table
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
    assert tables(page) == [[{"log_id": 2, "message": MARKUP}]]
    failed = evidence(monkeypatch, run, _Response(503, {"error": "busy"}))
    assert "could not be loaded" in texts(failed)


# ------------------------------------------------------------------ review
def _review_page(run: dict) -> None:
    """The Review tab for one run."""
    import streamlit as st

    from rca.ui import review_view

    updated = review_view.render(run, "Ops 1")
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


def test_approving_sends_the_decision_the_reviewer_and_judged_steps(sent) -> None:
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
                "reviewer": "Ops 1",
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
    review_view.render(run, "Ops 1")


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

    learned_view.render_page("Ops 1")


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
    monkeypatch.setattr(learned_view, "api", lambda *_, **__: _Response(200, [draft]))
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
    return json.loads(json.dumps(body, default=lambda moment: moment.isoformat()))


def drawn_dashboard(monkeypatch, response: _Response | None) -> AppTest:
    """The dashboard as drawn for this API answer."""
    import rca.ui.dashboard as dashboard

    monkeypatch.setattr(dashboard, "api", lambda *_, **__: response)
    page = AppTest.from_function(_dashboard_page, default_timeout=LOAD_S).run()
    assert not page.exception
    return page


def test_the_dashboard_shows_the_counts_and_every_incident(monkeypatch) -> None:
    rows = [
        incident(1, "SEV1", "open"),
        incident(2, "SEV2", "resolved", run_status="completed", root_cause_category="DISK_FULL"),
        incident(3, "SEV2", "in_progress", run_status="awaiting_review", confidence=0.4),
    ]
    page = drawn_dashboard(monkeypatch, _Response(200, dashboard_body(rows)))
    shown = {metric.label: metric.value for metric in page.metric}
    assert [shown[k] for k in ("All incidents", "Fixed", "Being worked on", "Not fixed yet")] == [
        "3",
        "1",
        "1",
        "1",
    ]
    assert (shown["Critical (SEV1)"], shown["High (SEV2)"]) == ("1", "2")
    assert (shown["Report needs checking"], shown["Not analysed yet"]) == ("1", "1")
    listed = incident_rows(page)
    assert [row["Incident"] for row in listed] == ["INC-5001", "INC-5002", "INC-5003"]
    assert listed[0]["Title"] == MARKUP  # ticket text stays in the table
    assert all(MARKUP not in item.value for item in page.markdown)


def test_the_incident_list_can_be_filtered(monkeypatch) -> None:
    rows = [incident(1, "SEV1", "open"), incident(2, "SEV2", "resolved")]
    page = drawn_dashboard(monkeypatch, _Response(200, dashboard_body(rows)))
    assert incident_rows(page)[0]["Severity"] == "Critical (SEV1)"
    fixed = next(box for box in page.multiselect if box.label == "Fixed?")
    fixed.set_value(["resolved"]).run()
    assert [row["Incident"] for row in incident_rows(page)] == ["INC-5002"]


def test_a_picked_row_opens_that_incident(monkeypatch) -> None:
    import rca.ui.dashboard as dashboard

    shown = [{"Incident": "INC-5001"}, {"Incident": "INC-5002"}]
    assert dashboard.picked_incident(shown, [1]) == "INC-5002"
    assert dashboard.picked_incident(shown, []) is None
    assert dashboard.picked_incident(shown, [7]) is None  # the list got shorter meanwhile


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (_Response(200, {"total": 0}), "There are no incidents yet"),
        (_Response(503, {"error": "the database is busy"}), "the database is busy"),
        (None, "is not answering"),
    ],
)
def test_the_dashboard_explains_when_there_is_nothing_to_show(
    monkeypatch, response, expected
) -> None:
    page = drawn_dashboard(monkeypatch, response)
    assert expected in "".join(item.value for item in [*page.info, *page.error])
    assert not page.metric
