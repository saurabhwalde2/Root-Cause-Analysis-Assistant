"""Hostile input to the API: never a 500, never past validation (TC-20).

The service behind the app is a recorder, so these tests need no database and show exactly
what got through validation.
"""

import asyncio
import json
import random
import string
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.agent_fakes import make_settings

from rca.api.main import MAX_BODY_BYTES, MAX_LOGS_BODY_BYTES, create_app
from rca.services.rca_service import NotFound

RUN_ID = "00000000-0000-4000-8000-000000000001"
GOOD_INCIDENT = {
    "incident_id": "INC-5001",
    "title": "Checkout failing",
    "symptom": "502 on /v1/checkout",
    "severity": "SEV2",
    "reported_at": "2026-11-02T10:41:00Z",
    "affected_services": ["api-gateway"],
}


class _RecordingService:
    """Accepts whatever passes validation and remembers it."""

    def __init__(self) -> None:
        """Start with no calls recorded."""
        self.received: list[tuple[str, Any]] = []
        # The per-minute POST limit is off: these tests send hundreds of requests on purpose.
        settings = make_settings(api_post_per_min=0)
        self.deps = SimpleNamespace(repo=self, settings=settings, gateway=None)

    def session_user(self, token_hash: str) -> dict:
        """Every token belongs to a lead, so requests get as far as validation."""
        return {"username": "lead-1", "role": "lead"}

    def password_hash(self, username: str) -> None:
        """No account can sign in."""

    def change_user(self, username: str, role: str | None, active: bool | None, by: str) -> bool:
        """Record the name and refuse the change (409)."""
        self.received.append(("change_user", username))
        return False

    def requests_today(self, model: str) -> int:
        """No requests used."""
        return 0

    def list_incidents(
        self,
        limit: int,
        offset: int,
        viewer: str | None,
        assigned_to: str | None,
        newest_first: bool,
    ) -> list[dict]:
        """No incidents."""
        return []

    def count_incidents(self, viewer: str | None, assigned_to: str | None) -> int:
        """No incidents."""
        return 0

    def create_incident(self, incident: dict, created_by: str) -> dict:
        """Record the incident as stored."""
        self.received.append(("create", incident))
        return incident

    def start_run(self, incident_id: str) -> str:
        """Record the request and return a fixed run ID."""
        self.received.append(("analyze", incident_id))
        return RUN_ID

    def get_run(self, run_id: str) -> dict:
        """Every run is unknown here (404)."""
        raise NotFound(f"run {run_id} not found")

    def review(self, run_id: str, review: Any) -> dict:
        """Record the review."""
        self.received.append(("review", review))
        return {}

    def shutdown(self) -> None:
        """Nothing to stop."""
        pass


@pytest.fixture
def api() -> tuple[TestClient, _RecordingService]:
    """A TestClient whose service only records what reached it."""
    service = _RecordingService()
    app = create_app(lambda: (service, lambda: None))
    signed_in = {"Authorization": "Bearer t"}
    with TestClient(
        app, base_url="http://localhost", raise_server_exceptions=False, headers=signed_in
    ) as client:
        yield client, service


BAD_IDS = [
    "INC-1'; DROP TABLE app.incidents;--",
    "INC-12",
    "../../etc/passwd",
    "INC-2041\n",
    "inc-2041",
    "",
    "INC-" + "9" * 50,
    123,
    None,
    ["INC-2041"],
]


@pytest.mark.parametrize("incident_id", BAD_IDS, ids=repr)
def test_malformed_incident_ids_are_422_and_never_reach_the_service(api, incident_id) -> None:
    client, service = api
    response = client.post("/analyze", json={"incident_id": incident_id})
    assert response.status_code == 422
    assert service.received == []


@pytest.mark.parametrize(
    "body",
    [
        {"incident_id": "INC-2041", "role": "admin"},  # unknown field
        {**GOOD_INCIDENT, "severity": "SEV0"},
        {**GOOD_INCIDENT, "reported_at": "yesterday"},
        {**GOOD_INCIDENT, "affected_services": ["api-gateway"] * 11},
        {**GOOD_INCIDENT, "affected_services": ["not-a-service"]},
        {**GOOD_INCIDENT, "title": "x" * 201},
        {**GOOD_INCIDENT, "symptom": {"$ne": ""}},
    ],
    ids=["unknown-field", "severity", "date", "too-many", "service", "long-title", "object"],
)
def test_invalid_bodies_are_422(api, body) -> None:
    client, service = api
    path = "/analyze" if set(body) <= {"incident_id", "role"} else "/incidents"
    assert client.post(path, json=body).status_code == 422
    assert service.received == []


def test_sql_meta_characters_in_free_text_are_accepted_as_plain_text(api) -> None:
    client, service = api
    hostile = "O'Brien said \"; DROP TABLE app.incidents; -- and \\x00 % _ $1"
    response = client.post("/incidents", json={**GOOD_INCIDENT, "title": hostile[:200]})
    assert response.status_code == 201
    assert service.received[0][1]["title"] == hostile[:200]  # parameterised SQL stores it as is


def test_a_body_of_unstated_size_is_read_only_up_to_the_limit(api) -> None:
    client, service = api
    chunk = b"x" * 16 * 1024
    read = 0
    sent: list[dict] = []

    async def receive() -> dict:
        """The next chunk of a 32 MB body, counted as it is read."""
        nonlocal read
        read += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": read < 32 * 1024 * 1024}

    async def send(message: dict) -> None:
        """Keep the answer."""
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/incidents",
        "raw_path": b"/incidents",
        "query_string": b"",
        "headers": [(b"host", b"localhost"), (b"transfer-encoding", b"chunked")],
    }
    asyncio.run(client.app(scope, receive, send))
    assert sent[0]["status"] == 413 and service.received == []
    assert read <= MAX_BODY_BYTES + len(chunk)


@pytest.mark.parametrize(("extra", "status"), [(0, 201), (1, 413)])
def test_a_body_sent_in_pieces_may_be_as_large_as_the_limit(api, extra: int, status: int) -> None:
    client, service = api
    body = json.dumps(GOOD_INCIDENT).encode()
    body += b" " * (MAX_BODY_BYTES + extra - len(body))
    pieces = (body[start : start + 10_000] for start in range(0, len(body), 10_000))
    headers = {"content-type": "application/json"}
    assert client.post("/incidents", content=pieces, headers=headers).status_code == status
    assert len(service.received) == (status == 201)  # the whole body reached the route


def test_only_the_logs_address_takes_a_large_body(api) -> None:
    client, _ = api
    headers = {"content-type": "application/json"}
    for path, size, status in (
        ("/incidents/INC-5001/logs", MAX_LOGS_BODY_BYTES, 422),
        ("/incidents/INC-5001/logs", MAX_LOGS_BODY_BYTES + 1, 413),
        ("/incidents/INC-5001/status", MAX_BODY_BYTES + 1, 413),
        ("/incidents/INC-5001/logs/1", MAX_BODY_BYTES + 1, 413),
    ):
        pieces = (b"x" * min(100_000, size - at) for at in range(0, size, 100_000))
        assert client.post(path, content=pieces, headers=headers).status_code == status


def test_oversized_and_malformed_bodies(api) -> None:
    client, _ = api
    big = json.dumps({**GOOD_INCIDENT, "symptom": "x" * 70_000})
    oversized = client.post("/incidents", content=big, headers={"content-type": "application/json"})
    assert oversized.status_code == 413
    broken = client.post(
        "/analyze", content="{not json", headers={"content-type": "application/json"}
    )
    assert broken.status_code == 422


@pytest.mark.parametrize("run_id", ["1; DROP TABLE x", "%27", "a" * 300, "..%2Fquota"])
def test_malformed_run_ids_are_404(api, run_id) -> None:
    client, _ = api
    assert client.get(f"/runs/{run_id}").status_code == 404


@pytest.mark.parametrize(
    "name", ["ops%001", "%00", "ab", "a" * 41, "ops%201", "ops'--", "%C3%BCser"]
)
def test_malformed_usernames_in_the_address_are_422(api, name) -> None:
    client, service = api
    assert client.post(f"/users/{name}", json={"active": False}).status_code == 422
    assert service.received == []


def test_a_username_in_the_address_is_read_in_lower_case(api) -> None:
    client, service = api
    assert client.post("/users/OPS-1", json={"active": False}).status_code == 409
    assert service.received == [("change_user", "ops-1")]


def test_review_decisions_are_checked(api) -> None:
    client, service = api
    for body in (
        {"decision": "approve"},
        {"decision": "corrected", "corrected_category": "SOMETHING_ELSE"},
        {"decision": "corrected"},  # a correction must say what is right
        {"decision": "approved", "corrected_category": "DNS_FAILURE"},
        {"decision": "approved", "comments": "x" * 2001},
        {"decision": "approved", "reviewer": "ops-2"},  # the name comes from the session
    ):
        assert client.post(f"/runs/{RUN_ID}/review", json=body).status_code == 422
    assert service.received == []


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.nip.io", "attacker.test:8000"])
def test_foreign_host_header_is_400_before_the_service(api, host) -> None:
    client, service = api
    response = client.post("/analyze", json={"incident_id": "INC-2041"}, headers={"host": host})
    assert response.status_code == 400
    assert client.get("/incidents", headers={"host": host}).status_code == 400
    assert service.received == []


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "api:8000"])
def test_api_answers_on_its_own_host_names(api, host) -> None:
    client, _ = api
    assert client.get("/incidents", headers={"host": host}).status_code == 200


def test_random_garbage_never_causes_a_500(api) -> None:
    client, _ = api
    rng = random.Random(7)
    alphabet = string.printable + "ü€‮\x00"
    paths = ["/analyze", "/incidents", f"/runs/{RUN_ID}/review", "/sign-in", "/register"]
    paths += ["/users/ops-1", "/incidents/INC-5001/assign"]
    for _ in range(200):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 300)))
        body = rng.choice([text, json.dumps(text), json.dumps({"incident_id": text})])
        response = client.post(
            rng.choice(paths), content=body, headers={"content-type": "application/json"}
        )
        assert response.status_code < 500, (body, response.text)
