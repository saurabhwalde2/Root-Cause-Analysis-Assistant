"""Only one API process may use a database: its run and review locks live in memory."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rca.api.main import create_app
from rca.config import Settings
from rca.db.pool import AlreadyRunning, DatabaseClaim, claim_database, connect

pytestmark = pytest.mark.integration


def test_a_second_api_process_is_refused_until_the_first_ends(
    settings: Settings, require_db: None
) -> None:
    first = claim_database(settings)
    try:
        with pytest.raises(AlreadyRunning, match="another API process"):
            claim_database(settings, wait_s=0.3)
    finally:
        first.close()
    claim_database(settings, wait_s=5).close()  # free again as soon as the first is gone


def cut(settings: Settings, claim: DatabaseClaim) -> None:
    """End the claim's connection from the server's side, as a database restart does."""
    with connect(settings, "owner", autocommit=True) as conn:
        assert conn.execute(
            "SELECT pg_terminate_backend(%s, 5000)", (claim.connection.info.backend_pid,)
        ).fetchone()[0]


def test_a_lock_lost_in_a_database_restart_is_taken_back(
    settings: Settings, require_db: None
) -> None:
    claim = DatabaseClaim(settings)
    try:
        assert claim.held()
        cut(settings, claim)
        assert claim.held()
        with pytest.raises(AlreadyRunning):
            claim_database(settings, wait_s=0.3)
    finally:
        claim.close()


def test_health_says_so_while_another_api_has_the_database(
    settings: Settings, require_db: None
) -> None:
    claim = DatabaseClaim(settings)
    deps = SimpleNamespace(settings=settings, gateway=None, repo=SimpleNamespace(ping=lambda: None))
    service = SimpleNamespace(deps=deps, claim=claim)
    app = create_app(lambda: (service, claim.close))
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/health").status_code == 200
        cut(settings, claim)
        second = claim_database(settings)
        try:
            refused = client.get("/health")
            assert refused.status_code == 503
            assert refused.json() == {"status": "degraded", "db": True, "llm": False}
        finally:
            second.close()
        assert client.get("/health").json()["status"] == "ok"  # free again, so taken back
