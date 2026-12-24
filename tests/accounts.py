"""Throwaway accounts in the test database."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from rca.config import Settings
from rca.db.pool import connect
from rca.db.repositories import Repository
from rca.services.accounts import Accounts

PASSWORD = "a long test password"
CLEAN_UP = (
    "DELETE FROM app.incident_assignments WHERE %(name)s IN (assigned_by, assigned_to)",
    "UPDATE app.incidents SET assigned_to = NULL WHERE assigned_to = %(name)s",
    "DELETE FROM app.analysis_runs WHERE incident_id IN "
    "(SELECT incident_id FROM app.incidents WHERE created_by = %(name)s)",
    "DELETE FROM app.incidents WHERE created_by = %(name)s",
    "DELETE FROM app.user_changes WHERE %(name)s IN (username, changed_by)",
    "DELETE FROM app.users WHERE username = %(name)s",
)


@contextmanager
def account(settings: Settings, role: str = "member") -> Iterator[tuple[str, str]]:
    """A new account's username and session token; it goes, with its incidents, afterwards."""
    username = f"test-{uuid.uuid4().hex[:8]}"
    accounts = Accounts(Repository(lambda: connect(settings, "owner", autocommit=True)))
    accounts.register(username, PASSWORD)
    if role == "lead":
        accounts.change_user(username, "lead", None, "rca-user")
    try:
        yield username, accounts.sign_in(username, PASSWORD)
    finally:
        with connect(settings, "owner") as conn:
            for statement in CLEAN_UP:
                conn.execute(statement, {"name": username})
