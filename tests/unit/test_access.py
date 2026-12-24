"""Who may call each API address: nobody without a session, and members only for their own work."""

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.agent_fakes import make_settings

from rca.api.main import ALL_SIGN_INS_PER_MIN, PostRateLimiter, create_app
from rca.api.routes import public, router
from rca.services.accounts import hash_password, password_matches
from rca.services.rca_service import NotFound

RUN_ID = "00000000-0000-4000-8000-000000000001"
TICKET = {
    "incident_id": "INC-5009",
    "title": "abc",
    "symptom": "abc",
    "severity": "SEV3",
    "reported_at": "2026-11-02T10:41:00Z",
}
DRAFT = {"title": "abc", "symptoms": "abc", "cause": "abc", "fix": "abc"}
# What a member gets from every address when the incident or run is someone else's, and the body
# to send. A list answers 200 with their own rows only (tests/integration/test_access_db.py).
FOR_A_MEMBER: dict[tuple[str, str], tuple[int, dict | None]] = {
    ("GET", "/me"): (200, None),
    ("POST", "/sign-out"): (204, None),
    ("POST", "/me/password"): (
        403,
        {"current_password": "wrong", "new_password": "another long password"},
    ),
    ("GET", "/users"): (200, None),
    ("POST", "/users/{username}"): (403, {"role": "lead"}),
    ("GET", "/incidents"): (200, None),
    ("GET", "/dashboard"): (200, None),
    ("POST", "/incidents"): (201, TICKET),
    ("GET", "/incidents/{incident_id}"): (404, None),
    ("POST", "/incidents/{incident_id}/logs"): (
        404,
        {"text": "ERROR failed", "service": "api-gateway", "timezone": "UTC", "save": True},
    ),
    ("DELETE", "/incidents/{incident_id}/logs/{paste_id}"): (404, None),
    ("POST", "/incidents/{incident_id}/assign"): (404, {"assigned_to": "ops-1"}),
    ("POST", "/incidents/{incident_id}/seen"): (404, None),
    ("GET", "/incidents/{incident_id}/latest-run"): (404, None),
    ("GET", "/incidents/{incident_id}/history"): (404, None),
    ("POST", "/incidents/{incident_id}/status"): (404, {"status": "resolved", "version": 0}),
    ("POST", "/incidents/{incident_id}/kb-drafts"): (404, DRAFT),
    ("GET", "/kb-drafts"): (200, None),
    ("POST", "/kb-drafts/{draft_id}/decision"): (403, {"decision": "approve"}),
    ("GET", "/kb-documents"): (200, None),
    ("GET", "/kb-documents/{doc_id}"): (200, None),  # reports cite any document to anyone
    ("POST", "/kb-documents"): (201, DRAFT),
    ("POST", "/runs/{run_id}/web-suggestion/kb-draft"): (404, None),
    ("POST", "/analyze"): (404, {"incident_id": "INC-5001"}),
    ("GET", "/runs/{run_id}"): (404, None),
    ("GET", "/runs/{run_id}/evidence"): (404, None),
    ("POST", "/runs/{run_id}/review"): (404, {"decision": "approved"}),
    ("POST", "/runs/{run_id}/web-suggestion/decision"): (404, {"decision": "accepted"}),
    ("GET", "/quota"): (200, None),
}


class Service:
    """One incident and its run, both of ops-2; a write to either is an error in the test."""

    def __init__(self) -> None:
        """Nobody is signed in yet."""
        self.user: dict | None = None
        self.runs_loaded = 0
        settings = make_settings(api_post_per_min=0)
        self.deps = SimpleNamespace(repo=self, settings=settings, gateway=None)

    def session_user(self, token_hash: str) -> dict | None:
        """Whoever the test signed in."""
        return self.user

    def end_session(self, token_hash: str) -> None:
        """Nothing to forget."""

    def password_hash(self, username: str) -> None:
        """No account can sign in."""

    def get_incident(self, incident_id: str) -> dict:
        """The incident of ops-2."""
        if incident_id != "INC-5001":
            raise NotFound(f"incident {incident_id} not found")
        return {"incident_id": incident_id, "created_by": "ops-2", "assigned_to": None}

    def start_run(self, incident_id: str, started_by: str) -> str:
        """No analysis may start here."""
        raise AssertionError("started an analysis of someone else's incident")

    def get_run(self, run_id: str) -> dict:
        """The run of that incident, the only one there is."""
        self.runs_loaded += 1
        if run_id != RUN_ID:
            raise NotFound(f"run {run_id} not found")
        return {"run_id": run_id, "incident_id": "INC-5001"}

    def run_incident(self, run_id: str) -> str:
        """The incident of that run."""
        if run_id != RUN_ID:
            raise NotFound(f"run {run_id} not found")
        return "INC-5001"

    def evidence_lines(self, run: dict) -> list[dict]:
        """The run cites nothing."""
        return []

    def count_incidents(self, viewer: str | None, assigned_to: str | None) -> int:
        """Must be asked for this member only."""
        assert viewer == "ops-1"
        return 0

    def list_incidents(
        self,
        limit: int,
        offset: int,
        viewer: str | None,
        assigned_to: str | None,
        newest_first: bool,
    ) -> list[dict]:
        """Must be asked for this member only."""
        assert viewer == "ops-1"
        return []

    def dashboard(self, bucket: str, limit: int, offset: int, newest: bool, viewer: str) -> dict:
        """Must be asked for this member only."""
        assert viewer == "ops-1"
        return {}

    def list_kb_drafts(
        self, status: str | None, viewer: str | None, limit: int, offset: int, incident_id: str
    ) -> list[dict]:
        """Must be asked for this member only."""
        assert viewer == "ops-1"
        return []

    def count_kb_drafts(self, status: str | None, viewer: str | None, incident_id: str) -> int:
        """Must be asked for this member only."""
        assert viewer == "ops-1"
        return 0

    def list_kb_documents(self, text: str | None, limit: int, offset: int) -> list[dict]:
        """The knowledge base is the same for everyone."""
        return []

    def count_kb_documents(self, text: str | None) -> int:
        """It is empty."""
        return 0

    def kb_document(self, doc_id: str) -> dict:
        """Any document."""
        return {"doc_id": doc_id}

    def create_kb_document(self, body: dict, created_by: str) -> dict:
        """Must be written under the name of whoever sent it."""
        assert created_by == "ops-1"
        return {}

    def create_incident(self, incident: dict, created_by: str) -> dict:
        """Must belong to whoever sent it."""
        assert created_by == "ops-1"
        return incident

    def list_users(self) -> list[dict]:
        """One account in use and one switched off."""
        account = {"role": "lead", "created_at": "2026-11-02T10:41:00Z"}
        return [
            account | {"username": "ops-2", "active": True},
            account | {"username": "ops-3", "active": False},
        ]

    def new_assignments(self, username: str) -> list[dict]:
        """Must be asked for this member only."""
        assert username == "ops-1"
        return []

    def quota(self) -> dict:
        """The same for everyone."""
        return {}


def send(client: TestClient, address: tuple[str, str], token: str = "") -> Any:
    """One request to `address` with its body, about the incident and run of ops-2."""
    names = {"incident_id": "INC-5001", "run_id": RUN_ID, "draft_id": 1, "username": "ops-2"}
    names |= {"paste_id": 1, "doc_id": "KI-001"}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    method, path = address
    body = FOR_A_MEMBER[address][1]
    return client.request(method, path.format(**names), json=body, headers=headers)


@pytest.fixture
def served() -> tuple[TestClient, Service]:
    """A client without a session, and the service behind it."""
    service = Service()
    app = create_app(lambda: (service, lambda: None))
    with TestClient(app, base_url="http://localhost") as client:
        yield client, service


def test_every_address_is_covered_here_or_open_on_purpose() -> None:
    addresses = {(method, route.path) for route in router.routes for method in route.methods}
    assert addresses == set(FOR_A_MEMBER)
    assert {route.path for route in public.routes} == {"/health", "/register", "/sign-in"}


@pytest.mark.parametrize("address", FOR_A_MEMBER, ids=" ".join)
def test_no_address_answers_without_a_session(served, address) -> None:
    client, _ = served
    assert send(client, address).status_code == 401
    ended = send(client, address, "ended")
    assert ended.status_code == 401 and ended.json() == {"error": "please sign in"}


@pytest.mark.parametrize("address", FOR_A_MEMBER, ids=" ".join)
def test_a_member_cannot_reach_other_peoples_work(served, address) -> None:
    client, service = served
    service.user = {"username": "ops-1", "role": "member"}
    assert send(client, address, "t").status_code == FOR_A_MEMBER[address][0]


def test_a_member_gets_only_the_names_of_accounts_in_use(served) -> None:
    client, service = served
    service.user = {"username": "ops-1", "role": "member"}
    assert send(client, ("GET", "/users"), "t").json() == [{"username": "ops-2", "active": True}]


def test_someone_elses_incident_reads_like_one_that_does_not_exist(served) -> None:
    client, service = served
    service.user = {"username": "ops-1", "role": "member"}
    client.headers["Authorization"] = "Bearer t"
    hidden, unknown = (client.get(f"/incidents/INC-500{n}").json()["error"] for n in (1, 2))
    assert hidden.replace("INC-5001", "INC-5002") == unknown


def test_someone_elses_run_reads_like_one_that_does_not_exist(served) -> None:
    client, service = served
    service.user = {"username": "ops-1", "role": "member"}
    client.headers["Authorization"] = "Bearer t"
    unknown_id = RUN_ID[:-1] + "2"
    hidden, unknown = (client.get(f"/runs/{run_id}") for run_id in (RUN_ID, unknown_id))
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json()["error"].replace(RUN_ID, unknown_id) == unknown.json()["error"]


@pytest.mark.parametrize("path", ["", "/evidence"])
def test_a_member_following_their_run_loads_it_once(served, path: str) -> None:
    client, service = served
    service.user = {"username": "ops-2", "role": "member"}
    answer = client.get(f"/runs/{RUN_ID}{path}", headers={"Authorization": "Bearer t"})
    assert answer.status_code == 200 and service.runs_loaded == 1


def test_the_api_description_is_not_served(served) -> None:
    client, _ = served
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_sign_ins_are_limited_per_username(served) -> None:
    client, _ = served
    body = {"username": "Ops-1", "password": "wrong"}
    codes = [client.post("/sign-in", json=body).status_code for _ in range(ALL_SIGN_INS_PER_MIN)]
    assert codes == [401] * 10 + [429] * (ALL_SIGN_INS_PER_MIN - 10)
    # The refused attempts did not use up the limit everyone shares.
    assert client.post("/sign-in", json=body | {"username": "ops-2"}).status_code == 401


def test_guessing_the_current_password_is_limited_like_a_sign_in(served, monkeypatch) -> None:
    client, service = served
    monkeypatch.setattr("rca.services.accounts.password_matches", lambda *_: False)  # quicker
    service.user = {"username": "ops-1", "role": "member"}
    guess = ("POST", "/me/password")
    assert [send(client, guess, "t").status_code for _ in range(11)] == [403] * 10 + [429]


def test_past_the_shared_limit_no_username_is_counted_or_remembered(served) -> None:
    client, _ = served
    limits = client.app.state
    while not limits.all_sign_ins.wait_s("all"):
        pass
    for name in ("made-up-1", "made-up-2"):
        body = {"username": name, "password": "wrong"}
        assert client.post("/sign-in", json=body).status_code == 429
    assert not limits.sign_ins._seen  # or a flood of made-up names would fill the memory


def test_signing_out_works_past_the_post_limit(served) -> None:
    client, service = served
    service.user = {"username": "ops-1", "role": "member"}
    client.app.state.post_limiter = PostRateLimiter(1)
    client.headers["Authorization"] = "Bearer t"
    assert [client.post("/incidents", json=TICKET).status_code for _ in "ab"] == [201, 429]
    assert client.post("/sign-out").status_code == 204


def test_a_password_is_stored_as_a_salted_hash() -> None:
    first, second = hash_password("a long test password"), hash_password("a long test password")
    assert first != second and "password" not in first
    assert password_matches("a long test password", first)
    assert not password_matches("a long test passworD", first)


def test_a_refused_password_is_not_sent_back(served) -> None:
    client, _ = served
    refused = client.post("/register", json={"username": "ops-1", "password": "short-pw"})
    assert refused.status_code == 422 and "short-pw" not in refused.text
