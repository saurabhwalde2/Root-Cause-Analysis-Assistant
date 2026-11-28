"""Checks on the dataset currently loaded by rca-seed. Skips if nothing is loaded."""

import pytest

pytestmark = pytest.mark.integration

PII_CHECKS = {
    "email in message": r"message ~* '[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}'",
    "email in attrs": r"attrs::text ~* '[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}'",
    "test card": r"(message || attrs::text) ~ '4111[ -]?1111|5555555555554444|3782[ -]?822463'",
    "bearer token": r"message ~* 'bearer\s+eyJ'",
    "raw +91 phone": r"attrs::text ~ '\+91 9\d{4}'",
    "raw user id": r"attrs->>'user_id' ~ '^u-'",
    "private ip": r"attrs::text ~ '\m10\.\d+\.\d+\.\d+'",
}


@pytest.fixture
def owner(connect_as):
    conn = connect_as("owner")
    if conn.execute("SELECT count(*) FROM app.log_events").fetchone()[0] == 0:
        pytest.skip("no dataset loaded (run rca-seed)")
    return conn


@pytest.mark.parametrize("name", sorted(PII_CHECKS))
def test_no_raw_pii_in_logs(owner, name: str) -> None:
    sql = f"SELECT count(*) FROM app.log_events WHERE {PII_CHECKS[name]}"  # noqa: S608 (constant)
    assert owner.execute(sql).fetchone()[0] == 0


def test_no_raw_email_in_tickets(owner) -> None:
    assert (
        owner.execute(
            "SELECT count(*) FROM app.incidents WHERE symptom ~* '@example\\.com'"
        ).fetchone()[0]
        == 0
    )


def test_every_incident_has_a_label(owner) -> None:
    n_inc = owner.execute("SELECT count(*) FROM app.incidents").fetchone()[0]
    n_gt = owner.execute("SELECT count(*) FROM eval.ground_truth").fetchone()[0]
    assert n_inc == n_gt > 0


def test_external_provider_is_a_service_without_logs(owner) -> None:
    tier = owner.execute(
        "SELECT tier FROM app.services WHERE service_id = 'ext-payment-provider'"
    ).fetchone()[0]
    n = owner.execute(
        "SELECT count(*) FROM app.log_events WHERE service_id = 'ext-payment-provider'"
    ).fetchone()[0]
    assert tier == "external" and n == 0
