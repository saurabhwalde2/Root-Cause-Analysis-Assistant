"""RCAService masking, storage errors, review races and run start-up, with a fake graph and
repository (no database)."""

import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from tests.agent_fakes import make_settings

from rca.api.main import create_app
from rca.schemas.api import StatusChange
from rca.schemas.state import HumanReview
from rca.services import rca_service
from rca.services.rca_service import RCAService

RUN_ID = "00000000-0000-4000-8000-000000000001"
INCIDENT = {
    "incident_id": "INC-5001",
    "title": "Checkout failing for ops-team@example.com",
    "symptom": "502 on /v1/checkout",
    "severity": "SEV2",
    "reported_at": "2026-11-02T10:41:00Z",
    "affected_services": ["api-gateway"],
}
# Fits the 2,000-character limit as typed, but every address grows when it is masked.
# Each address is shorter than its placeholder, so masking makes the text longer.
EMAIL_HEAVY = ("contact ops@ex.io " * 200)[:2000]


def stored_incident(incident_id: str) -> dict:
    """An app.incidents row as the repository returns it."""
    return {
        **INCIDENT,
        "incident_id": incident_id,
        "reported_at": datetime(2026, 11, 2, tzinfo=UTC),
        "status": "open",
        "status_version": 0,
        "status_changed_at": None,
        "created_by": None,
        "assigned_to": None,
    }


class FakeGraph:
    """Records what it is invoked with; a paused run has no pending interrupts.

    `on_start(state)` and `on_resume(review)` let a test act as the graph's nodes would.
    """

    def __init__(self) -> None:
        """Start with no invocations and no node behaviour."""
        self.invoked: list[Any] = []
        self.on_start: Callable[[Any], None] = lambda state: None
        self.on_resume: Callable[[dict], None] = lambda review: None

    def invoke(self, payload: Any, config: dict, durability: str | None = None) -> dict:
        """Record the payload: a resume Command for a review, else the initial state."""
        self.invoked.append(payload)
        self.durability = durability
        if hasattr(payload, "resume"):
            self.on_resume(payload.resume)
        else:
            self.on_start(payload)
        return {}

    def get_state(self, config: dict) -> SimpleNamespace:
        """A snapshot with nothing pending."""
        return SimpleNamespace(interrupts=[])


class FakeRepo:
    """Keeps incidents, runs and reviews in memory; `taken` simulates a parallel insert."""

    def __init__(self, run_status: str = "completed", taken: bool = False) -> None:
        """One run in `run_status`; `taken` makes the next incident insert a duplicate."""
        self.incidents: list[dict] = []
        self.reviews: list[dict] = []
        self.started: list[str] = []
        self.started_by: list[str | None] = []
        self.run_status = run_status
        self.taken = taken
        self.status_events: list[dict] = []
        self.report: dict | None = None
        self.drafts: list[dict] = []
        self.interrupted: list[tuple[str, int]] = []

    def session_user(self, token_hash: str) -> dict:
        """Every token belongs to lead-1."""
        return {"username": "lead-1", "role": "lead"}

    def fail_orphan(self, run_id: str, older_than_s: int) -> bool:
        """Remember which run was closed as interrupted."""
        self.interrupted.append((run_id, older_than_s))
        return True

    def get_incident(self, incident_id: str) -> dict | None:
        """The stored incident with this ID, if any."""
        return next((i for i in self.incidents if i["incident_id"] == incident_id), None)

    def pasted_logs(self, incident_id: str) -> list[dict]:
        """No pasted logs."""
        return []

    def latest_run_id(self, incident_id: str, run_mode: str) -> str | None:
        """The one run, for every incident but INC-5002, which was never analysed."""
        self.latest_mode = run_mode
        return None if incident_id == "INC-5002" else RUN_ID

    def create_incident(self, incident: dict, created_by: str | None = None) -> None:
        """Store the incident, or fail as PostgreSQL does on a duplicate key."""
        if self.taken:
            raise psycopg.errors.UniqueViolation("duplicate key value")
        self.incidents.append({**incident, "created_by": created_by})

    def start_run(
        self, incident_id: str, run_mode: str, model: str, started_by: str | None = None
    ) -> str:
        """Record a new run and return its ID."""
        self.started.append(incident_id)
        self.started_by.append(started_by)
        return str(uuid.uuid4())

    def runs_since(self, username: str, since: datetime) -> int:
        """How many runs this person started; all of them are from today."""
        assert since <= datetime.now(UTC)
        return self.started_by.count(username)

    def withdraw_kb_draft(self, draft_id: int, withdrawn_by: str) -> bool:
        """Withdraw a published draft; False for any other."""
        draft = self.get_kb_draft(draft_id)
        if draft is None or draft["status"] != "published":
            return False
        draft.update(status="withdrawn", withdrawn_by=withdrawn_by)
        return True

    def finish_run(self, run_id: str, status: str, *rest: Any, **kwargs: Any) -> None:
        """Runs need no closing here."""

    def get_run(self, run_id: str) -> dict:
        """The one run, in its current status, with the reviews stored so far."""
        return {
            "run_id": run_id,
            "status": self.run_status,
            "reviews": list(self.reviews),
            "report": self.report,
        }

    def insert_review(
        self, run_id: str, decision: str, *rest: Any, step_verdicts: list | None = None
    ) -> None:
        """Store a review the way get_run returns it."""
        category, origin, comments, reviewer, *verdicts = rest
        self.reviews.append(
            {
                "decision": decision,
                "corrected_category": category,
                "corrected_origin": origin,
                "comments": comments,
                "reviewer": reviewer,
                "step_verdicts": (verdicts[0] if verdicts else step_verdicts) or [],
            }
        )

    def log_lines(self, log_ids: list[int]) -> list[dict]:
        """No log lines."""
        return []

    def create_kb_draft(self, draft: dict) -> int:
        """Keep the draft as waiting; return its ID."""
        self.drafts.append({**draft, "draft_id": len(self.drafts) + 1, "status": "draft"})
        return len(self.drafts)

    def open_kb_draft(self, incident_id: str) -> int | None:
        """The incident's waiting or approved draft, if any."""
        return next(
            (
                d["draft_id"]
                for d in self.drafts
                if d["incident_id"] == incident_id and d["status"] in ("draft", "approved")
            ),
            None,
        )

    def get_kb_draft(self, draft_id: int) -> dict | None:
        """One draft, or None."""
        return next((d for d in self.drafts if d["draft_id"] == draft_id), None)

    def list_kb_drafts(
        self,
        status: str | None = None,
        limit: int = 100,
        viewer: str | None = None,
        offset: int = 0,
        incident_id: str | None = None,
    ) -> list[dict]:
        """Drafts, optionally one status."""
        return [d for d in self.drafts if status is None or d["status"] == status]

    def count_kb_drafts(
        self, status: str | None = None, viewer: str | None = None, incident_id: str | None = None
    ) -> int:
        """How many drafts there are."""
        return len(self.list_kb_drafts(status))

    def decide_kb_draft(self, draft_id: int, to_status: str, decided_by: str) -> bool:
        """Decide a waiting draft, or reject an approved one; False if it was already decided."""
        draft = self.get_kb_draft(draft_id)
        allowed = ("draft", "approved") if to_status == "rejected" else ("draft",)
        if draft is None or draft["status"] not in allowed:
            return False
        draft.update(status=to_status, decided_by=decided_by)
        return True

    def list_incidents(
        self,
        limit: int | None = None,
        offset: int = 0,
        viewer: str | None = None,
        assigned_to: str | None = None,
        newest_first: bool = False,
    ) -> list[dict]:
        """The stored incidents, paged as the database pages them."""
        end = None if limit is None else offset + limit
        return (self.incidents[::-1] if newest_first else self.incidents)[offset:end]

    def count_incidents(self, viewer: str | None = None, assigned_to: str | None = None) -> int:
        """How many incidents are stored."""
        return len(self.incidents)

    def change_status(
        self,
        incident_id: str,
        version: int,
        to_status: str,
        comment: str | None,
        verified_check: str | None,
        changed_by: str,
    ) -> str | None:
        """Change the stored incident if `version` still matches, as the database does."""
        incident = self.get_incident(incident_id)
        if incident is None or incident["status_version"] != version:
            return None
        from_status = incident["status"]
        incident.update(status=to_status, status_version=version + 1)
        self.status_events.append(
            {
                "incident_id": incident_id,
                "from_status": from_status,
                "to_status": to_status,
                "comment": comment,
                "verified_check": verified_check,
                "changed_by": changed_by,
                "changed_at": "2026-12-17T10:00:00Z",
            }
        )
        return from_status

    def status_history(self, incident_id: str) -> list[dict]:
        """The recorded changes of one incident."""
        return [event for event in self.status_events if event["incident_id"] == incident_id]

    def incident_overview(self, run_mode: str, viewer: str | None = None) -> list[dict]:
        """The rows set in `overview`, remembering which run mode was asked for."""
        self.overview_mode = run_mode
        return getattr(self, "overview", [])


@pytest.fixture
def make_service(monkeypatch) -> Iterator[Callable[..., RCAService]]:
    """Build an RCAService over a fake graph and the given fake repository."""
    monkeypatch.setattr(rca_service, "build_graph", lambda deps, checkpointer: FakeGraph())
    monkeypatch.setattr(rca_service, "describe", lambda run, log_lines: {})
    built: list[RCAService] = []

    def build(repo: FakeRepo, workers: int = 2, **settings: Any) -> RCAService:
        deps = SimpleNamespace(repo=repo, settings=make_settings(**settings), gateway=None)
        built.append(RCAService(deps, checkpointer=None, workers=workers))
        return built[-1]

    yield build
    for service in built:
        service.shutdown()


def api(service: RCAService) -> TestClient:
    """A TestClient over `service`, signed in as lead-1."""
    app = create_app(lambda: (service, service.shutdown))
    return TestClient(
        app,
        base_url="http://localhost",
        raise_server_exceptions=False,
        headers={"Authorization": "Bearer t"},
    )


def wait_until(condition: Callable[[], bool], timeout_s: float = 5.0) -> None:
    """Return once `condition()` holds; fail the test after `timeout_s`."""
    end = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


@pytest.mark.parametrize(
    ("backup", "left"),
    [("", {"m-1": 440, "m-2": 440}), ("m-3", {"m-1": 440, "m-2": 440, "m-3": 80})],
)
def test_quota_lists_each_model_with_its_own_limit(make_service, backup, left) -> None:
    repo = FakeRepo()
    repo.requests_today = lambda model: 10
    models = {"llm_model_default": "m-1", "llm_model_fallback": "m-2", "llm_model_backup": backup}
    quota = make_service(repo, llm_rpd=500, llm_backup_rpd=100, **models).quota()
    assert quota["left"] == left and quota["limit_per_model"] == 450


def test_incident_text_is_masked_before_it_is_stored(make_service) -> None:
    repo = FakeRepo()
    with api(make_service(repo)) as client:
        assert client.post("/incidents", json=INCIDENT).status_code == 201
    assert "<EMAIL_" in repo.incidents[0]["title"]
    assert "ops-team@example.com" not in repo.incidents[0]["title"]


def test_incident_too_long_once_masked_is_422_not_500(make_service) -> None:
    repo = FakeRepo()
    with api(make_service(repo)) as client:
        response = client.post("/incidents", json={**INCIDENT, "symptom": EMAIL_HEAVY})
    assert response.status_code == 422
    assert "too long once personal data is masked" in response.json()["error"]
    assert repo.incidents == []


@pytest.mark.parametrize(
    "reported_at",
    ["0001-01-01T00:00:00Z", "1999-12-31T23:59:59Z", "9999-12-31T23:00:00Z", "2999-01-01T00:00:00"],
)
def test_implausible_report_time_is_422(make_service, reported_at: str) -> None:
    repo = FakeRepo()
    with api(make_service(repo)) as client:
        response = client.post("/incidents", json={**INCIDENT, "reported_at": reported_at})
    assert response.status_code == 422
    assert repo.incidents == []


def test_incident_inserted_by_a_parallel_request_is_409_not_500(make_service) -> None:
    with api(make_service(FakeRepo(taken=True))) as client:
        response = client.post("/incidents", json=INCIDENT)
    assert response.status_code == 409
    assert "INC-5001 already exists" in response.json()["error"]


def test_review_comment_is_masked_when_recorded(make_service) -> None:
    repo = FakeRepo(run_status="completed")
    review = HumanReview(decision="approved", comments="reviewer.one@example.com still sees 502")
    make_service(repo).review(RUN_ID, review)
    assert repo.reviews[0]["comments"].startswith("<EMAIL_")
    assert "reviewer.one@example.com" not in repo.reviews[0]["comments"]


def test_review_comment_is_masked_in_the_resume_value(make_service) -> None:
    service = make_service(FakeRepo(run_status="awaiting_review"))
    review = HumanReview(decision="rejected", comments="ask reviewer.one@example.com")
    service.review(RUN_ID, review)
    resumed = service.graph.invoked[0].resume  # this value is written to the checkpoint
    assert "<EMAIL_" in resumed["comments"]
    assert "reviewer.one@example.com" not in resumed["comments"]


def test_review_comment_too_long_once_masked_is_422(make_service) -> None:
    repo = FakeRepo(run_status="completed")
    with api(make_service(repo)) as client:
        body = {"decision": "approved", "comments": EMAIL_HEAVY}
        response = client.post(f"/runs/{RUN_ID}/review", json=body)
    assert response.status_code == 422
    assert repo.reviews == []


def test_double_click_on_a_paused_run_resumes_it_once(make_service) -> None:
    repo = FakeRepo(run_status="awaiting_review")
    service = make_service(repo)

    def resume(review: dict) -> None:  # what human_review_node and finalize_node do
        time.sleep(0.05)  # long enough for the second click to arrive mid-resume
        repo.insert_review(RUN_ID, review["decision"], None, None, None, review["reviewer"])
        repo.run_status = "completed"

    service.graph.on_resume = resume
    clicks = [
        threading.Thread(target=service.review, args=(RUN_ID, HumanReview(decision="approved")))
        for _ in range(2)
    ]
    for click in clicks:
        click.start()
    for click in clicks:
        click.join()
    assert len(service.graph.invoked) == 1
    assert len(repo.reviews) == 1


@pytest.mark.parametrize(
    ("second", "stored"),
    [("approved", ["approved"]), ("rejected", ["approved", "rejected"])],
)
def test_a_review_whose_run_did_not_close_is_finished_by_the_next_click(
    make_service, second: str, stored: list[str]
) -> None:
    repo = FakeRepo(run_status="awaiting_review")
    repo.insert_review(RUN_ID, "approved", None, None, None, "local-user")  # then it failed
    service = make_service(repo)

    def close_run(review: dict) -> None:  # what finalize_node does
        repo.run_status = "completed"

    service.graph.on_resume = close_run
    run = service.review(RUN_ID, HumanReview(decision=second))
    assert run["status"] == "completed"
    assert [review["decision"] for review in run["reviews"]] == stored
    # The graph goes on with the stored decision, never with the new one.
    assert [call.resume["decision"] for call in service.graph.invoked] == ["approved"]


def test_a_different_later_review_of_a_finished_run_is_still_recorded(make_service) -> None:
    repo = FakeRepo(run_status="completed")
    service = make_service(repo)
    service.review(RUN_ID, HumanReview(decision="approved"))
    service.review(RUN_ID, HumanReview(decision="approved"))  # repeated: not stored again
    service.review(RUN_ID, HumanReview(decision="rejected", comments="wrong service"))
    assert [r["decision"] for r in repo.reviews] == ["approved", "rejected"]


def test_a_review_of_an_outdated_page_is_refused(make_service) -> None:
    repo = FakeRepo(run_status="completed")
    with api(make_service(repo)) as client:

        def send(decision: str, seen: int | None) -> int:
            body = {"decision": decision} | ({} if seen is None else {"reviews_seen": seen})
            return client.post(f"/runs/{RUN_ID}/review", json=body).status_code

        assert send("approved", 0) == 200
        assert send("approved", 0) == 200  # the same click again, not a conflict
        assert send("rejected", 0) == 409  # another page, opened before that review
        assert [r["decision"] for r in repo.reviews] == ["approved"]
        assert send("rejected", 1) == 200
        assert send("approved", None) == 200  # clients that do not send it work as before
    assert [r["decision"] for r in repo.reviews] == ["approved", "rejected", "approved"]


def test_latest_run_is_the_run_null_or_404(make_service) -> None:
    repo = FakeRepo()
    repo.incidents = [{"incident_id": "INC-5001"}, {"incident_id": "INC-5002"}]
    service = make_service(repo)
    with api(service) as client:
        found = client.get("/incidents/INC-5001/latest-run")
        assert found.status_code == 200 and found.json()["run"]["run_id"] == RUN_ID
        assert client.get("/incidents/INC-5002/latest-run").json() == {"run": None}
        assert client.get("/incidents/INC-5003/latest-run").status_code == 404
        assert client.get("/incidents/nonsense/latest-run").status_code == 422
    assert repo.latest_mode == service.default_run_mode


def test_a_run_says_which_review_limit_applies(make_service) -> None:
    service = make_service(FakeRepo(), review_confidence=0.8)
    assert service.get_run(RUN_ID)["review_threshold"] == 0.8


def test_repeated_analyze_returns_the_run_in_progress(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))
    service = make_service(repo)
    release = threading.Event()
    service.graph.on_start = lambda state: release.wait(5)

    first = service.start_run("INC-5001")
    assert service.start_run("INC-5001") == first
    assert repo.started == ["INC-5001"]

    release.set()
    wait_until(lambda: first not in service._live)
    assert service.start_run("INC-5001") != first  # finished, so a new click starts a new run


def test_analyze_is_429_once_the_run_queue_is_full(make_service) -> None:
    repo = FakeRepo()
    repo.incidents += [stored_incident(f"INC-500{n}") for n in range(1, 4)]
    service = make_service(repo, workers=1, run_queue_max=2)
    release = threading.Event()
    service.graph.on_start = lambda state: release.wait(5)
    with api(service) as client:
        first = client.post("/analyze", json={"incident_id": "INC-5001"})
        assert client.post("/analyze", json={"incident_id": "INC-5002"}).status_code == 202
        refused = client.post("/analyze", json={"incident_id": "INC-5003"})
        again = client.post("/analyze", json={"incident_id": "INC-5001"})
        release.set()
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "30"
    assert "already queued or running" in refused.json()["error"]
    assert repo.started == ["INC-5001", "INC-5002"]  # the refused run left no row behind
    assert again.json()["run_id"] == first.json()["run_id"]  # a repeat still gets its run


def test_the_daily_limit_counts_one_persons_new_analyses_only(make_service) -> None:
    repo = FakeRepo()
    repo.incidents += [stored_incident(f"INC-500{n}") for n in range(1, 4)]
    service = make_service(repo, runs_per_user_per_day=2)
    service.deps.gateway = object()
    release = threading.Event()
    service.graph.on_start = lambda state: release.wait(5)
    with api(service) as client:
        first, _, repeated, refused = (
            client.post("/analyze", json={"incident_id": f"INC-500{n}"}) for n in (1, 2, 1, 3)
        )
        release.set()
    assert repeated.json()["run_id"] == first.json()["run_id"]  # still running, so not a new one
    assert refused.status_code == 429 and "2 analyses" in refused.json()["error"]
    assert int(refused.headers["retry-after"]) > 0
    service = make_service(repo, runs_per_user_per_day=2)
    service.start_run("INC-5003", started_by="lead-1", wait=True)  # no model, nothing to save
    service.deps.gateway = object()
    service.start_run("INC-5003", started_by="ops-2", wait=True)
    service.start_run("INC-5003", wait=True)  # the evaluation
    service = make_service(repo, runs_per_user_per_day=0)  # off
    service.deps.gateway = object()
    service.start_run("INC-5003", started_by="lead-1", wait=True)


def test_posts_past_the_per_minute_limit_are_429(make_service) -> None:
    repo = FakeRepo()
    with api(make_service(repo, api_post_per_min=2)) as client:
        codes = [
            client.post("/incidents", json={**INCIDENT, "incident_id": f"INC-500{n}"})
            for n in range(1, 4)
        ]
        still_reads = client.get("/incidents")
    assert [response.status_code for response in codes] == [201, 201, 429]
    assert 1 <= int(codes[2].headers["retry-after"]) <= 60
    assert len(repo.incidents) == 2
    assert still_reads.status_code == 200  # only POSTs are counted


def test_refused_posts_and_a_full_queue_are_logged(make_service, caplog) -> None:
    caplog.set_level(logging.WARNING, logger="rca.api")
    repo = FakeRepo()
    repo.incidents += [stored_incident("INC-5001")]
    with api(make_service(repo, run_queue_max=0, api_post_per_min=1)) as client:
        for _ in range(4):
            client.post("/analyze", json={"incident_id": "INC-5001"})
    full, *blocked = [r.getMessage() for r in caplog.records if r.name == "rca.api"]
    assert "already queued or running" in full
    assert len(blocked) == 1 and "over 1 a minute" in blocked[0]  # once a minute, not per request


def test_incidents_are_paged_with_the_total_in_a_header(make_service) -> None:
    repo = FakeRepo()
    repo.incidents += [stored_incident(f"INC-50{n:02d}") for n in range(12)]
    with api(make_service(repo)) as client:
        everything = client.get("/incidents")
        page = client.get("/incidents", params={"limit": 5, "offset": 10})
        too_big = client.get("/incidents", params={"limit": 501})
        negative = client.get("/incidents", params={"offset": -1})
    assert len(everything.json()) == 12  # no parameters: the whole list, as before
    assert everything.headers["x-total-count"] == "12"
    assert [i["incident_id"] for i in page.json()] == ["INC-5010", "INC-5011"]
    assert page.headers["x-total-count"] == "12"
    assert too_big.status_code == 422
    assert negative.status_code == 422


def test_dashboard_pages_its_rows_but_counts_every_incident(make_service) -> None:
    repo = FakeRepo()
    reported = datetime(2026, 11, 1, tzinfo=UTC)
    repo.overview = [
        {
            "incident_id": f"INC-50{n:02d}",
            "title": "t",
            "severity": "SEV2",
            "reported_at": reported,
            "run_status": None,
            "run_id": None,
        }
        for n in range(6)
    ]
    with api(make_service(repo)) as client:
        body = client.get("/dashboard", params={"limit": 2, "offset": 4}).json()
        newest = client.get("/dashboard", params={"limit": 2, "offset": 1, "newest_first": True})
    assert body["total"] == 6
    assert body["unresolved"] == 6
    assert body["trend"][0]["reported"] == 6
    assert [row["incident_id"] for row in body["incidents"]] == ["INC-5004", "INC-5005"]
    assert [r["incident_id"] for r in newest.json()["incidents"]] == ["INC-5004", "INC-5003"]


@pytest.mark.parametrize("path", ["/incidents", "/dashboard"])
def test_an_offset_too_big_for_the_database_is_refused(make_service, path: str) -> None:
    with api(make_service(FakeRepo())) as client:
        assert client.get(path, params={"offset": 2**63}).status_code == 422


def test_one_incident_can_be_read(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))
    with api(make_service(repo)) as client:
        assert client.get("/incidents/INC-5001").json()["incident_id"] == "INC-5001"
        assert client.get("/incidents/INC-5002").status_code == 404


def status_body(status: str, version: int = 0, **extra: Any) -> dict:
    """A POST /incidents/{id}/status body."""
    return {"status": status, "version": version, **extra}


def test_status_change_is_recorded_with_who_and_a_masked_comment(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))
    with api(make_service(repo)) as client:
        started = client.post(
            "/incidents/INC-5001/status",
            json=status_body("in_progress", comment="paged ops-team@example.com"),
        )
        resolved = client.post(
            "/incidents/INC-5001/status",
            json=status_body("resolved", 1, verified_check="Error rate back under 1 %"),
        )
        history = client.get("/incidents/INC-5001/history").json()
    assert started.status_code == 200 and started.json()["status"] == "in_progress"
    assert resolved.status_code == 200 and resolved.json()["version"] == 2
    assert [(e["from_status"], e["to_status"]) for e in history["history"]] == [
        ("open", "in_progress"),
        ("in_progress", "resolved"),
    ]
    first = repo.status_events[0]
    assert first["changed_by"] == "lead-1"  # from the session
    assert first["comment"].startswith("paged <EMAIL_")  # masked before it is stored


@pytest.mark.parametrize(
    ("severity", "body", "message"),
    [
        ("SEV2", status_body("resolved"), "how you confirmed it's fixed"),
        (
            "SEV1",
            status_body("resolved", verified_check="p95 normal"),
            "(SEV1) incident needs a note",
        ),
    ],
    ids=["no-check-or-comment", "sev1-without-comment"],
)
def test_resolving_needs_proof_of_recovery(make_service, severity, body, message) -> None:
    repo = FakeRepo()
    repo.incidents.append({**stored_incident("INC-5001"), "severity": severity})
    with api(make_service(repo)) as client:
        response = client.post("/incidents/INC-5001/status", json=body)
    assert response.status_code == 422
    assert message in response.json()["error"]
    assert repo.status_events == []


def test_a_stale_or_repeated_status_change_is_409(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append({**stored_incident("INC-5001"), "status_version": 3})
    with api(make_service(repo)) as client:
        stale = client.post("/incidents/INC-5001/status", json=status_body("in_progress", 2))
        same = client.post("/incidents/INC-5001/status", json=status_body("open", 3))
    assert (
        stale.status_code == 409 and "updated INC-5001 since you opened it" in stale.json()["error"]
    )
    assert same.status_code == 409 and "already marked as not fixed yet" in same.json()["error"]
    assert repo.status_events == []


@pytest.mark.parametrize(
    ("path", "body", "code"),
    [
        ("/incidents/INC-9999/status", status_body("in_progress"), 404),
        ("/incidents/inc-1;drop/status", status_body("in_progress"), 422),
        ("/incidents/INC-5001/status", status_body("closed"), 422),
        ("/incidents/INC-5001/status", status_body("in_progress", -1), 422),
        ("/incidents/INC-5001/status", status_body("in_progress", changed_by="ops-2"), 422),
        ("/incidents/INC-5001/status", {"status": "in_progress"}, 422),
    ],
)
def test_bad_status_changes_are_refused(make_service, path, body, code) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))
    with api(make_service(repo)) as client:
        assert client.post(path, json=body).status_code == code
    assert repo.status_events == []


def test_a_review_records_who_is_signed_in(make_service) -> None:
    repo = FakeRepo(run_status="completed")
    with api(make_service(repo)) as client:
        path = f"/runs/{RUN_ID}/review"
        as_other = client.post(path, json={"decision": "approved", "reviewer": "ops-2"})
        assert client.post(path, json={"decision": "approved"}).status_code == 200
    assert as_other.status_code == 422
    assert [review["reviewer"] for review in repo.reviews] == ["lead-1"]


def test_the_deadline_starts_when_a_worker_picks_the_run_up(make_service) -> None:
    repo = FakeRepo()
    repo.incidents += [stored_incident("INC-5001"), stored_incident("INC-5002")]
    service = make_service(repo, workers=1)
    release = threading.Event()
    deadlines: dict[str, float] = {}

    def run(state: Any) -> None:
        deadlines[state.incident.incident_id] = state.deadline_at
        if state.incident.incident_id == "INC-5001":
            release.wait(5)

    service.graph.on_start = run
    service.start_run("INC-5001")
    service.start_run("INC-5002")  # waits for the only worker
    wait_until(lambda: "INC-5001" in deadlines)
    time.sleep(0.2)
    released_at = time.time()
    release.set()
    wait_until(lambda: "INC-5002" in deadlines)
    assert deadlines["INC-5002"] >= released_at + service.deps.settings.run_deadline_s
    assert service.graph.durability == "sync"  # so a crash never repeats a finished step


def test_shutdown_lets_a_running_analysis_finish(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))
    service = make_service(repo)
    started, finished = threading.Event(), threading.Event()

    def run(state: Any) -> None:
        started.set()
        time.sleep(0.3)
        finished.set()

    service.graph.on_start = run
    service.start_run("INC-5001")
    assert started.wait(5)
    service.shutdown()
    assert finished.is_set() and repo.interrupted == []


def test_shutdown_closes_the_runs_it_cannot_wait_for(make_service) -> None:
    repo = FakeRepo()
    repo.incidents += [stored_incident("INC-5001"), stored_incident("INC-5002")]
    service = make_service(repo, workers=1)
    started, release = threading.Event(), threading.Event()

    def run(state: Any) -> None:
        started.set()
        release.wait(5)

    service.graph.on_start = run
    running = service.start_run("INC-5001")
    queued = service.start_run("INC-5002")  # never gets a worker
    assert started.wait(5)
    try:
        service.shutdown(wait_s=0.1)
        # Closed now, whatever their age, so nobody waits for a run that will never end.
        assert sorted(repo.interrupted) == sorted([(running, 0), (queued, 0)])
        assert len(service.graph.invoked) == 1
    finally:
        release.set()


def test_shutdown_survives_a_database_that_is_already_gone(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))

    def gone(run_id: str, older_than_s: int) -> bool:
        raise psycopg.OperationalError("connection refused")

    repo.fail_orphan = gone
    service = make_service(repo)
    release = threading.Event()
    service.graph.on_start = lambda state: release.wait(5)
    service.start_run("INC-5001")
    try:
        service.shutdown(wait_s=0)  # the pools still have to be closed after this
    finally:
        release.set()


def test_dashboard_counts_demo_runs_and_shows_a_dead_run_as_failed(make_service) -> None:
    repo = FakeRepo()
    long_ago = datetime(2026, 1, 1, tzinfo=UTC)
    base = {"title": "t", "severity": "SEV1", "reported_at": long_ago}
    repo.overview = [
        {**base, "incident_id": "INC-1", "run_status": None, "run_id": None},
        {
            **base,
            "incident_id": "INC-2",
            "run_status": "running",
            "run_id": RUN_ID,
            "started_at": long_ago,
        },
        {
            **base,
            "incident_id": "INC-3",
            "run_status": "completed",
            "run_id": RUN_ID,
            "review_decision": "approved",
            "confidence": None,
            "incident_status": "resolved",
            "status_changed_at": long_ago,
        },
    ]
    with api(make_service(repo)) as client:
        response = client.get("/dashboard")
    assert response.status_code == 200
    body = response.json()
    assert repo.overview_mode == "demo"
    assert body["total"] == 3
    assert body["counts"]["active"] == 0  # no process is running INC-2's run any more
    assert body["counts"]["failed"] == 1
    assert body["counts"]["resolved"] == 1
    assert body["unresolved"] == 2
    assert body["resolutions"] == {"resolved": 1, "in_progress": 0, "unresolved": 2}
    assert body["by_level"]["critical"]["unresolved"] == 2
    assert body["bucket"] == "day" and body["trend"][0]["reported"] == 3
    assert body["review_threshold"] == 0.6


class CountingRepo(FakeRepo):
    """Remembers who the incidents were counted for; each viewer has one of their own."""

    def __init__(self) -> None:
        """No counts yet."""
        super().__init__()
        self.counted: list[str | None] = []

    def incident_overview(self, run_mode: str, viewer: str | None = None) -> list[dict]:
        """One incident named after the viewer, slow enough for a second request to arrive."""
        self.counted.append(viewer)
        time.sleep(0.05)
        reported_at = datetime(2026, 11, 1, tzinfo=UTC)
        row = {"incident_id": f"INC-{viewer}", "title": "t", "severity": "SEV3"}
        return [row | {"reported_at": reported_at, "run_status": None, "run_id": None}]

    def assign(self, *_: Any) -> bool:
        """The account exists."""
        return True


def test_open_dashboards_share_one_count_per_viewer(make_service, monkeypatch) -> None:
    repo = CountingRepo()
    service = make_service(repo)
    viewers = [None, "member-1", "member-2"] * 10
    with ThreadPoolExecutor(len(viewers)) as pool:
        shown = list(pool.map(lambda viewer: service.dashboard(viewer=viewer), viewers))
    assert sorted(repo.counted, key=str) == [None, "member-1", "member-2"]
    for viewer, figures in zip(viewers, shown, strict=True):
        assert [row["incident_id"] for row in figures["incidents"]] == [f"INC-{viewer}"]
    monkeypatch.setattr(rca_service, "FIGURES_MAX_AGE_S", 0)
    service.dashboard()
    assert len(repo.counted) == 4


@pytest.mark.parametrize("change", ["create", "assign", "status", "run", "review", "resume"])
def test_a_change_shows_on_the_dashboard_at_once(make_service, change: str) -> None:
    repo = CountingRepo()
    service = make_service(repo)
    ticket = {
        "incident_id": "INC-5009",
        "title": "Checkout is slow",
        "symptom": "Pages take a minute to load",
        "severity": "SEV3",
        "reported_at": datetime(2026, 11, 1, tzinfo=UTC),
    }
    if change != "create":
        stored = {"status": "open", "status_version": 0, "status_changed_at": None}
        repo.incidents.append(ticket | stored)
    service.dashboard()
    if change == "create":
        service.create_incident(ticket)
    elif change == "assign":
        service.assign("INC-5009", "member-1", "lead-1")
    elif change == "status":
        service.change_status(
            "INC-5009", StatusChange(status="in_progress", version=0), changed_by="lead-1"
        )
    elif change == "run":
        service.graph.on_start = lambda state: service.dashboard()  # "analysing" is shown
        service.start_run("INC-5009", wait=True)
        assert len(repo.counted) == 2
    else:
        repo.run_status = "awaiting_review" if change == "resume" else "completed"
        service.review(RUN_ID, HumanReview(decision="approved", reviewer="lead-1"))
    counts = len(repo.counted)
    service.dashboard()
    assert len(repo.counted) == counts + 1


def test_a_count_that_began_before_a_change_is_not_kept(make_service) -> None:
    repo = CountingRepo()
    service = make_service(repo)
    repo.incidents.append({"incident_id": "INC-5009"})
    count = repo.incident_overview

    def changed_meanwhile(run_mode: str, viewer: str | None = None) -> list[dict]:
        """The incident is assigned after the rows were read."""
        rows = count(run_mode, viewer)
        if len(repo.counted) == 1:
            service.assign("INC-5009", "member-1", "lead-1")
        return rows

    repo.incident_overview = changed_meanwhile
    service.dashboard()
    service.dashboard()
    assert len(repo.counted) == 2


def test_dashboard_trend_bucket_is_checked(make_service) -> None:
    repo = FakeRepo()
    repo.overview = [
        {
            "incident_id": "INC-1",
            "title": "t",
            "severity": "SEV3",
            "reported_at": datetime(2026, 11, 1, 4, 30, tzinfo=UTC),
            "run_status": None,
            "run_id": None,
        }
    ]
    with api(make_service(repo)) as client:
        hourly = client.get("/dashboard", params={"bucket": "hour"})
        weekly = client.get("/dashboard", params={"bucket": "week"})
    assert hourly.status_code == 200
    assert hourly.json()["trend"] == [
        {
            "period": "2026-11-01T10:00:00+05:30",
            "critical": 0,
            "high": 0,
            "medium": 1,
            "low": 0,
            "reported": 1,
            "resolved": 0,
            "open": 1,
        }
    ]
    assert weekly.status_code == 422


# ------------------------------------------------------------------ per-step verdicts
TWO_STEPS = {
    "recommended_fix": [
        {"order": 1, "action": "Roll back", "risk": "low"},
        {"order": 2, "action": "Restart", "risk": "medium"},
    ]
}


def test_step_verdicts_are_stored_with_the_review_and_their_notes_masked(make_service) -> None:
    repo = FakeRepo()
    repo.report = TWO_STEPS
    body = {
        "decision": "approved",
        "step_verdicts": [
            {"order": 2, "verdict": "wrong", "note": "ask ops-team@example.com first"},
            {"order": 1, "verdict": "good", "note": "  "},
        ],
    }
    with api(make_service(repo)) as client:
        response = client.post(f"/runs/{RUN_ID}/review", json=body)
    assert response.status_code == 200
    stored = repo.reviews[-1]["step_verdicts"]
    assert [(v["order"], v["verdict"]) for v in stored] == [(1, "good"), (2, "wrong")]
    assert stored[0]["note"] is None and stored[1]["note"].startswith("ask <EMAIL_")


@pytest.mark.parametrize(
    "verdicts",
    [
        [{"order": 3, "verdict": "good"}],
        [{"order": 1, "verdict": "good"}, {"order": 1, "verdict": "wrong"}],
        [{"order": 1, "verdict": "maybe"}],
        [{"order": 1, "verdict": "good", "extra": "x"}],
    ],
    ids=["step-not-in-report", "same-step-twice", "unknown-verdict", "unknown-field"],
)
def test_bad_step_verdicts_are_refused(make_service, verdicts) -> None:
    repo = FakeRepo()
    repo.report = TWO_STEPS
    with api(make_service(repo)) as client:
        response = client.post(
            f"/runs/{RUN_ID}/review", json={"decision": "approved", "step_verdicts": verdicts}
        )
    assert response.status_code == 422
    assert repo.reviews == []


# ------------------------------------------------------------------ learned fixes
def draft_body(**extra: Any) -> dict:
    """A POST /incidents/{id}/kb-drafts body."""
    return {
        "title": "Checkout fails after a config release",
        "symptoms": "Checkout returns 502",
        "cause": "A config key was dropped",
        "fix": "Restored the key and redeployed; mail ops-team@example.com if it returns",
        "verification": "502s stopped",
        "error_codes": ["CFG-4001"],
        **extra,
    }


def fixed_incident(repo: FakeRepo, incident_id: str = "INC-5001") -> None:
    """Add an incident that an engineer marked fixed."""
    repo.incidents.append({**stored_incident(incident_id), "status": "resolved"})


def test_a_fixed_incident_becomes_a_masked_draft_waiting_for_approval(make_service) -> None:
    repo = FakeRepo()
    fixed_incident(repo)
    with api(make_service(repo)) as client:
        response = client.post("/incidents/INC-5001/kb-drafts", json=draft_body())
        again = client.post("/incidents/INC-5001/kb-drafts", json=draft_body())
        listed = client.get("/kb-drafts", params={"status": "draft"})
    assert response.status_code == 201
    draft = response.json()
    assert draft["status"] == "draft" and draft["incident_id"] == "INC-5001"
    assert "<EMAIL_" in draft["fix"] and "example.com" not in draft["fix"]
    assert again.status_code == 409 and "already has" in again.json()["error"]
    assert [d["draft_id"] for d in listed.json()] == [1]


@pytest.mark.parametrize(
    ("setup", "path", "body", "code"),
    [
        ("open", "/incidents/INC-5001/kb-drafts", draft_body(), 409),
        ("none", "/incidents/INC-5001/kb-drafts", draft_body(), 404),
        ("fixed", "/incidents/INC-5001/kb-drafts", draft_body(error_codes=["bad"]), 422),
        ("fixed", "/incidents/INC-5001/kb-drafts", draft_body(fix=""), 422),
        ("fixed", "/incidents/INC-5001/kb-drafts", draft_body(created_by="ops-2"), 422),
    ],
    ids=["not-fixed-yet", "unknown-incident", "bad-error-code", "empty-fix", "typed-name"],
)
def test_bad_drafts_are_refused(make_service, setup, path, body, code) -> None:
    repo = FakeRepo()
    if setup == "fixed":
        fixed_incident(repo)
    elif setup == "open":
        repo.incidents.append(stored_incident("INC-5001"))
    with api(make_service(repo)) as client:
        response = client.post(path, json=body)
    assert response.status_code == code
    assert repo.drafts == []


def test_a_report_names_the_withdrawn_fixes_it_cites(make_service, monkeypatch) -> None:
    repo = FakeRepo()
    service = make_service(repo)
    cited = {
        "kb:LRN-0007#c1": {"kind": "document", "doc_id": "LRN-0007"},
        "kb:KI-001#c1": {"kind": "document", "doc_id": "KI-001"},
        "log:7": {"kind": "log"},
    }
    monkeypatch.setattr(rca_service, "describe", lambda run, log_lines: cited)
    asked = []
    repo.withdrawn_fixes = lambda ids: asked.append(ids) or [{"doc_id": "LRN-0007"}]
    assert service.get_run(RUN_ID)["withdrawn_fixes"] == [{"doc_id": "LRN-0007"}]
    assert asked == [["KI-001", "LRN-0007"]]


def test_a_draft_keeps_one_line_per_step(make_service) -> None:
    repo = FakeRepo()
    fixed_incident(repo)
    with api(make_service(repo)) as client:
        fix = "Stop  it\n\n  Start it\nmail ops-team@example.com"
        draft = client.post("/incidents/INC-5001/kb-drafts", json=draft_body(fix=fix)).json()
    lines = draft["fix"].split("\n")
    assert lines[:2] == ["Stop it", "Start it"] and lines[2].startswith("mail <EMAIL_")


def test_a_document_is_a_masked_draft_and_an_update_needs_fix_steps(
    make_service, monkeypatch
) -> None:
    repo = FakeRepo()
    service = make_service(repo)
    sections = {"KI-001": {"Resolution": "1. Do it."}, "DOC-001": {"Overview": "About it."}}

    def kb_document(doc_id: str) -> dict:
        """Two documents, one without fix steps."""
        if doc_id not in sections:
            raise rca_service.NotFound(f"document {doc_id} not found")
        return {"sections": sections[doc_id]}

    monkeypatch.setattr(service, "kb_document", kb_document)
    with api(service) as client:
        new = client.post("/kb-documents", json=draft_body())
        update = client.post("/kb-documents", json=draft_body(replaces_doc_id="KI-001"))
        codes = [
            client.post("/kb-documents", json=draft_body(replaces_doc_id=doc_id)).status_code
            for doc_id in ("DOC-001", "KI-999", "not an id")
        ]
    assert new.status_code == update.status_code == 201
    assert "<EMAIL_" in new.json()["fix"] and new.json()["created_by"] == "lead-1"
    assert new.json()["replaces_doc_id"] is None
    assert update.json()["replaces_doc_id"] == "KI-001"
    assert codes == [409, 404, 422] and len(repo.drafts) == 2


def web_run(**suggestion: Any) -> dict:
    """A run of INC-5001 whose solution from the web was accepted."""
    step = {"action": "Start the broker.", "risk": "low", "how": "h", "check": "c", "source": 2}
    found = {
        "decision": "accepted",
        "cause": "The broker is down",
        "steps": [step, step | {"action": "Look again", "how": "", "check": ""}],
        "sources": [{"number": 2, "title": "t", "url": "https://example.org/a"}],
    }
    return {
        "run_id": RUN_ID,
        "incident_id": "INC-5001",
        "status": "completed",
        "reviews": [],
        "report": {"origin_service": "unlisted-system"},
        "steps": [{"output": {"knowledge": {"query_codes": ["CFG-4001", "x"]}}}],
        "web_suggestion": found | suggestion,
    }


def web_service(make_service, monkeypatch, run: dict) -> tuple[RCAService, FakeRepo]:
    """A service with that run and its fixed incident."""
    repo = FakeRepo()
    fixed_incident(repo)
    repo.status_history = lambda incident_id: [
        {"to_status": "resolved", "comment": "orders move again", "verified_check": None}
    ]
    service = make_service(repo)
    monkeypatch.setattr(service, "get_run", lambda run_id: run)
    monkeypatch.setattr(service, "run_incident", lambda run_id: "INC-5001")
    return service, repo


def test_the_web_solution_that_fixed_it_becomes_a_draft(make_service, monkeypatch) -> None:
    service, _ = web_service(make_service, monkeypatch, web_run())
    path = f"/runs/{RUN_ID}/web-suggestion/kb-draft"
    with api(service) as client:
        saved, again = client.post(path), client.post(path)
    draft = saved.json()
    assert saved.status_code == 201 and again.status_code == 409
    assert (draft["status"], draft["incident_id"]) == ("draft", "INC-5001")
    assert draft["cause"] == "The broker is down"
    assert draft["fix"] == "Start the broker. How: h. Check: c.\nLook again."
    assert draft["verification"] == "orders move again"
    assert draft["source_urls"] == ["https://example.org/a"]
    assert draft["origin_service"] is None and draft["error_codes"] == ["CFG-4001"]


def test_web_steps_too_long_for_a_draft_keep_their_actions(make_service, monkeypatch) -> None:
    long = {"action": "a" * 290, "risk": "low", "how": "h" * 390, "check": "c" * 290, "source": 2}
    run = web_run(steps=[long] * 5)
    service, _ = web_service(make_service, monkeypatch, run)
    assert service.draft_web_solution(RUN_ID, "ops-1")["fix"] == "\n".join(["a" * 290] * 5)


@pytest.mark.parametrize("decision", [None, "rejected"])
def test_only_an_accepted_web_solution_becomes_a_draft(make_service, monkeypatch, decision) -> None:
    service, repo = web_service(make_service, monkeypatch, web_run(decision=decision))
    with pytest.raises(rca_service.Conflict, match="no accepted solution"):
        service.draft_web_solution(RUN_ID, "ops-1")
    assert repo.drafts == []


def test_a_web_solution_is_not_saved_before_the_incident_is_fixed(
    make_service, monkeypatch
) -> None:
    service, repo = web_service(make_service, monkeypatch, web_run())
    repo.incidents[0]["status"] = "open"
    with pytest.raises(rca_service.Conflict, match="as fixed"):
        service.draft_web_solution(RUN_ID, "ops-1")


def test_only_a_published_fix_can_be_withdrawn(make_service) -> None:
    repo = FakeRepo()
    fixed_incident(repo)
    with api(make_service(repo)) as client:
        client.post("/incidents/INC-5001/kb-drafts", json=draft_body())
        early = client.post("/kb-drafts/1/decision", json={"decision": "withdraw"})
        repo.drafts[0] |= {"status": "published", "published_doc_id": "LRN-0001"}
        withdrawn = client.post("/kb-drafts/1/decision", json={"decision": "withdraw"})
        twice = client.post("/kb-drafts/1/decision", json={"decision": "withdraw"})
        listed = client.get("/kb-drafts", params={"status": "withdrawn"})
    assert early.status_code == twice.status_code == 409
    assert withdrawn.json()["withdrawn_by"] == "lead-1"
    assert [draft["draft_id"] for draft in listed.json()] == [1]


def test_an_approved_draft_can_be_rejected_until_it_is_published(make_service) -> None:
    repo = FakeRepo()
    fixed_incident(repo)
    with api(make_service(repo)) as client:
        client.post("/incidents/INC-5001/kb-drafts", json=draft_body())
        approved = client.post("/kb-drafts/1/decision", json={"decision": "approve"})
        twice = client.post("/kb-drafts/1/decision", json={"decision": "approve"})
        rejected = client.post("/kb-drafts/1/decision", json={"decision": "reject"})
        repo.drafts[0]["status"] = "published"
        late = client.post("/kb-drafts/1/decision", json={"decision": "reject"})
        missing = client.post("/kb-drafts/9/decision", json={"decision": "approve"})
        bad_status = client.get("/kb-drafts", params={"status": "live"})
    assert approved.status_code == 200
    assert (approved.json()["status"], approved.json()["decided_by"]) == ("approved", "lead-1")
    assert twice.status_code == 409 and "already approved" in twice.json()["error"]
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert late.status_code == 409
    assert missing.status_code == 404
    assert bad_status.status_code == 422


def test_evidence_marks_the_lines_hidden_from_the_model(make_service) -> None:
    repo = FakeRepo()
    repo.log_lines = lambda log_ids: [{"log_id": log_id, "message": "m"} for log_id in log_ids]
    run = {
        "report": {"evidence_refs": ["log:7", "kb:KI-001#c1"]},
        "steps": [{"output": {"log_findings": {"quarantined_log_ids": [9]}}}, {"output": None}],
    }
    lines = make_service(repo).evidence_lines(run)
    assert [(line["log_id"], line["quarantined"]) for line in lines] == [(7, False), (9, True)]


def closing_fails(repo: FakeRepo, times: int) -> list[str]:
    """Make the repository's first `times` finish_run calls fail; return the statuses sent."""
    sent: list[str] = []

    def finish_run(run_id: str, status: str, *rest: Any, **kwargs: Any) -> None:
        sent.append(status)
        if len(sent) <= times:
            raise psycopg.OperationalError("connection lost")

    repo.finish_run = finish_run
    return sent


def crash(state: Any) -> None:
    """A graph that fails."""
    raise RuntimeError("boom")


def test_closing_a_run_is_tried_again_once(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))
    sent = closing_fails(repo, times=1)
    service = make_service(repo)
    service.graph.on_start = crash
    service.start_run("INC-5001", wait=True)
    assert sent == ["failed", "failed"]


def test_a_run_that_cannot_be_closed_is_logged_and_frees_its_place(make_service, caplog) -> None:
    repo = FakeRepo()
    repo.incidents.append(stored_incident("INC-5001"))
    closing_fails(repo, times=2)
    service = make_service(repo)
    service.graph.on_start = crash
    run_id = service.start_run("INC-5001", wait=True)
    [record] = [r for r in caplog.records if "could not be saved" in r.getMessage()]
    assert record.run_id == run_id and record.levelno == logging.ERROR
    assert not service._live


def test_a_second_draft_stored_by_a_parallel_request_is_a_conflict(make_service) -> None:
    repo = FakeRepo()
    repo.incidents.append({**stored_incident("INC-5001"), "status": "resolved"})

    def taken(draft: dict) -> int:
        """Another request stored its draft after this one looked."""
        raise psycopg.errors.UniqueViolation("duplicate key value")

    repo.create_kb_draft = taken
    draft = {"title": "Pool", "symptoms": "502", "cause": "small pool", "fix": "raise it"}
    with api(make_service(repo)) as client:
        response = client.post("/incidents/INC-5001/kb-drafts", json=draft)
    assert response.status_code == 409
    assert "already has a known-problem draft" in response.json()["error"]
