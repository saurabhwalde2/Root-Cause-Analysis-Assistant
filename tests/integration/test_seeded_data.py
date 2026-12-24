"""Checks on the dataset currently loaded by rca-seed. Skips if nothing is loaded."""

import pytest

from rca.data_gen.seed import clear_tables

pytestmark = pytest.mark.integration

PII_CHECKS = {
    "email in message": r"message ~* '[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}'",
    "email in attrs": r"attrs::text ~* '[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}'",
    "test card": r"(message || attrs::text) ~ '4111[ -]?1111|5555555555554444|3782[ -]?822463'",
    "bearer token": r"message ~* 'bearer\s+eyJ'",
    "raw +91 phone": r"attrs::text ~ '\+91 9\d{4}'",
    "raw user id": r"attrs->>'user_id' ~ '^u-'",
    "public source ip": r"attrs->>'source_ip' ~ '^\d'",
    "private ip": r"attrs::text ~ '\m10\.\d+\.\d+\.\d+'",
}


@pytest.fixture
def owner(connect_as):
    """An owner connection; skips if no dataset is loaded."""
    conn = connect_as("owner")
    if conn.execute("SELECT count(*) FROM app.log_events").fetchone()[0] == 0:
        pytest.skip("no dataset loaded (run rca-seed)")
    return conn


@pytest.mark.parametrize("name", sorted(PII_CHECKS))
def test_no_raw_pii_in_logs(owner, name: str) -> None:
    sql = f"SELECT count(*) FROM app.log_events WHERE {PII_CHECKS[name]}"  # noqa: S608 - constant
    assert owner.execute(sql).fetchone()[0] == 0


def test_no_raw_email_in_tickets(owner) -> None:
    assert (
        owner.execute(
            "SELECT count(*) FROM app.incidents WHERE symptom ~* '@example\\.com'"
        ).fetchone()[0]
        == 0
    )


def test_every_label_has_its_incident(owner) -> None:
    # Custom incidents created through the API have no label; seeded ones all do.
    missing = owner.execute(
        "SELECT count(*) FROM eval.ground_truth g "
        "WHERE NOT EXISTS (SELECT 1 FROM app.incidents i WHERE i.incident_id = g.incident_id)"
    ).fetchone()[0]
    assert missing == 0
    assert owner.execute("SELECT count(*) FROM eval.ground_truth").fetchone()[0] > 0


def test_external_providers_are_services_without_logs(owner) -> None:
    # Works for either seeded system: shop (payment provider) or IT (ISP, mail relay, MFA).
    externals = owner.execute(
        "SELECT count(*) FROM app.services WHERE tier = 'external'"
    ).fetchone()[0]
    n = owner.execute(
        "SELECT count(*) FROM app.log_events e JOIN app.services s USING (service_id) "
        "WHERE s.tier = 'external'"
    ).fetchone()[0]
    assert externals > 0 and n == 0


def test_a_reload_keeps_todays_model_requests_and_clears_the_rest(connect_as) -> None:
    conn = connect_as("owner", autocommit=False)
    count = "SELECT count(*) FROM app.llm_calls WHERE NOT cached AND model = 'probe'"
    conn.execute(
        "INSERT INTO app.llm_calls (task, model, cached, usage_date_pt) VALUES "
        "('t', 'probe', false, (now() AT TIME ZONE 'America/Los_Angeles')::date), "
        "('t', 'probe', true, (now() AT TIME ZONE 'America/Los_Angeles')::date), "
        "('t', 'probe', false, '2026-01-01')"
    )
    clear_tables(conn)
    assert conn.execute(count).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM app.llm_calls WHERE cached").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM app.incidents").fetchone()[0] == 0
    conn.rollback()


def test_a_reload_numbers_new_drafts_after_published_and_withdrawn_fixes(connect_as) -> None:
    conn = connect_as("owner", autocommit=False)
    conn.execute(
        "INSERT INTO kb.documents (doc_id, doc_type, title, source_path, content_sha256) "
        "VALUES ('LRN-90041', 'learned', 'probe', 'learned/LRN-90041', 'probe')"
    )
    conn.execute(  # its document was deleted since
        "INSERT INTO app.kb_withdrawals (doc_id, withdrawn_by) VALUES ('LRN-90045', 'lead-1')"
    )
    clear_tables(conn)
    conn.execute(
        "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom) "
        "VALUES ('INC-999905', 'probe', '2026-11-02T10:41:00Z', 'SEV4', 'used by a test')"
    )
    draft_id = conn.execute(
        "INSERT INTO app.kb_drafts (incident_id, title, symptoms, cause, fix, created_by) "
        "VALUES ('INC-999905', 'probe', 's', 'c', 'f', 'Ops 1') RETURNING draft_id"
    ).fetchone()[0]
    conn.rollback()
    assert draft_id == 90046
