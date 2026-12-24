"""Incident status changes against the Docker database: one transaction, stale versions
refused, history append-only for the API role."""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import errors

from rca.db.repositories import Repository

pytestmark = pytest.mark.integration
PROBE = "INC-999903"


@pytest.fixture
def repo(connect_as) -> Iterator[Repository]:
    """A Repository as rca_app over one probe incident, removed (as the owner) afterwards."""
    app = connect_as("app")
    owner = connect_as("owner")

    @contextmanager
    def connect() -> Iterator[psycopg.Connection]:
        yield app

    repository = Repository(connect)
    repository.create_incident(
        {
            "incident_id": PROBE,
            "title": "status probe",
            "symptom": "used by a test",
            "severity": "SEV4",
            "reported_at": "2026-11-02T10:41:00Z",
            "affected_services": [],
        }
    )
    try:
        yield repository
    finally:
        owner.execute("DELETE FROM app.incidents WHERE incident_id = %s", (PROBE,))


def test_a_change_updates_the_incident_and_its_history_together(repo) -> None:
    assert repo.get_incident(PROBE)["status"] == "open"
    assert repo.change_status(PROBE, 0, "in_progress", "rolling back", None, "Ops 1") == "open"
    assert repo.change_status(PROBE, 1, "resolved", None, "p95 normal", "Ops 1") == "in_progress"
    row = repo.get_incident(PROBE)
    assert (row["status"], row["status_version"]) == ("resolved", 2)
    assert row["status_changed_at"] is not None
    history = repo.status_history(PROBE)
    assert [(e["from_status"], e["to_status"]) for e in history] == [
        ("open", "in_progress"),
        ("in_progress", "resolved"),
    ]
    assert history[1]["verified_check"] == "p95 normal"


def test_a_stale_version_writes_nothing(repo) -> None:
    assert repo.change_status(PROBE, 5, "resolved", "late click", None, "Ops 1") is None
    assert repo.get_incident(PROBE)["status"] == "open"
    assert repo.status_history(PROBE) == []


def test_the_api_role_cannot_rewrite_history(repo, connect_as) -> None:
    repo.change_status(PROBE, 0, "in_progress", None, None, "Ops 1")
    app = connect_as("app")
    for sql in (
        "UPDATE app.incident_status_events SET to_status = 'resolved'",
        "DELETE FROM app.incident_status_events",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            app.execute(sql)


def test_the_database_refuses_an_unknown_status(repo, connect_as) -> None:
    app = connect_as("app")
    with pytest.raises(errors.CheckViolation):
        app.execute("UPDATE app.incidents SET status = 'closed' WHERE incident_id = %s", (PROBE,))
