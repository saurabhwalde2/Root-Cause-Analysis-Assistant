"""RCAService masking, storage errors, review races and run start-up, with a fake graph and
repository (no database)."""

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from tests.agent_fakes import make_settings

from rca.api.main import create_app
from rca.schemas.state import HumanReview
from rca.services import rca_service
from rca.services.rca_service import RCAService

RUN_ID = "00000000-0000-4000-8000-000000000001"
INCIDENT = {
    "incident_id": "INC-5001",
    "title": "Checkout failing for ops@corp.io",
    "symptom": "502 on /v1/checkout",
    "severity": "SEV2",
    "reported_at": "2026-11-02T10:41:00Z",
    "affected_services": ["api-gateway"],
}
# Fits the 2,000-character limit as typed, but every address grows when it is masked.
EMAIL_HEAVY = ("contact ops@corp.io " * 100)[:2000]


def stored_incident(incident_id: str) -> dict:
    """An app.incidents row as the repository returns it."""
    return {
        **INCIDENT,
        "incident_id": incident_id,
        "reported_at": datetime(2026, 11, 2, tzinfo=UTC),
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

    def invoke(self, payload: Any, config: dict) -> dict:
        """Record the payload: a resume Command for a review, else the initial state."""
        self.invoked.append(payload)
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
        self.run_status = run_status
        self.taken = taken

    def get_incident(self, incident_id: str) -> dict | None:
        """The stored incident with this ID, if any."""
        return next((i for i in self.incidents if i["incident_id"] == incident_id), None)

    def create_incident(self, incident: dict) -> None:
        """Store the incident, or fail as PostgreSQL does on a duplicate key."""
        if self.taken:
            raise psycopg.errors.UniqueViolation("duplicate key value")
        self.incidents.append(incident)

    def start_run(self, incident_id: str, run_mode: str, model: str) -> str:
        """Record a new run and return its ID."""
        self.started.append(incident_id)
        return str(uuid.uuid4())

    def finish_run(self, run_id: str, status: str, *rest: Any, **kwargs: Any) -> None:
        """Runs need no closing here."""

    def get_run(self, run_id: str) -> dict:
        """The one run, in its current status, with the reviews stored so far."""
        return {"run_id": run_id, "status": self.run_status, "reviews": list(self.reviews)}

    def insert_review(self, run_id: str, decision: str, *rest: Any) -> None:
        """Store a review the way get_run returns it."""
        category, origin, comments, reviewer = rest
        self.reviews.append(
            {
                "decision": decision,
                "corrected_category": category,
                "corrected_origin": origin,
                "comments": comments,
                "reviewer": reviewer,
            }
        )

    def log_lines(self, log_ids: list[int]) -> list[dict]:
        """No log lines."""
        return []


@pytest.fixture
def make_service(monkeypatch) -> Iterator[Callable[..., RCAService]]:
    """Build an RCAService over a fake graph and the given fake repository."""
    monkeypatch.setattr(rca_service, "build_graph", lambda deps, checkpointer: FakeGraph())
    monkeypatch.setattr(rca_service, "describe", lambda run, log_lines: {})
    built: list[RCAService] = []

    def build(repo: FakeRepo, workers: int = 2) -> RCAService:
        deps = SimpleNamespace(repo=repo, settings=make_settings(), gateway=None)
        built.append(RCAService(deps, checkpointer=None, workers=workers))
        return built[-1]

    yield build
    for service in built:
        service.shutdown()


def api(service: RCAService) -> TestClient:
    """A TestClient over `service`."""
    app = create_app(lambda: (service, service.shutdown))
    return TestClient(app, base_url="http://localhost", raise_server_exceptions=False)


def wait_until(condition: Callable[[], bool], timeout_s: float = 5.0) -> None:
    """Return once `condition()` holds; fail the test after `timeout_s`."""
    end = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def test_incident_text_is_masked_before_it_is_stored(make_service) -> None:
    repo = FakeRepo()
    with api(make_service(repo)) as client:
        assert client.post("/incidents", json=INCIDENT).status_code == 201
    assert "<EMAIL_" in repo.incidents[0]["title"]
    assert "ops@corp.io" not in repo.incidents[0]["title"]


def test_incident_too_long_once_masked_is_422_not_500(make_service) -> None:
    repo = FakeRepo()
    with api(make_service(repo)) as client:
        response = client.post("/incidents", json={**INCIDENT, "symptom": EMAIL_HEAVY})
    assert response.status_code == 422
    assert "too long once personal data is masked" in response.json()["error"]
    assert repo.incidents == []


def test_incident_inserted_by_a_parallel_request_is_409_not_500(make_service) -> None:
    with api(make_service(FakeRepo(taken=True))) as client:
        response = client.post("/incidents", json=INCIDENT)
    assert response.status_code == 409
    assert "INC-5001 already exists" in response.json()["error"]


def test_review_comment_is_masked_when_recorded(make_service) -> None:
    repo = FakeRepo(run_status="completed")
    review = HumanReview(decision="approved", comments="jane.doe@corp.com still sees 502")
    make_service(repo).review(RUN_ID, review)
    assert repo.reviews[0]["comments"].startswith("<EMAIL_")
    assert "jane.doe@corp.com" not in repo.reviews[0]["comments"]


def test_review_comment_is_masked_in_the_resume_value(make_service) -> None:
    service = make_service(FakeRepo(run_status="awaiting_review"))
    review = HumanReview(decision="rejected", comments="ask jane.doe@corp.com")
    service.review(RUN_ID, review)
    resumed = service.graph.invoked[0].resume  # this value is written to the checkpoint
    assert "<EMAIL_" in resumed["comments"]
    assert "jane.doe@corp.com" not in resumed["comments"]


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


def test_a_different_later_review_of_a_finished_run_is_still_recorded(make_service) -> None:
    repo = FakeRepo(run_status="completed")
    service = make_service(repo)
    service.review(RUN_ID, HumanReview(decision="approved"))
    service.review(RUN_ID, HumanReview(decision="approved"))  # repeated: not stored again
    service.review(RUN_ID, HumanReview(decision="rejected", comments="wrong service"))
    assert [r["decision"] for r in repo.reviews] == ["approved", "rejected"]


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
