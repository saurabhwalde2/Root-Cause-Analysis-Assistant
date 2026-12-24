"""Accounts and who sees what, against the real database."""

from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from tests.accounts import PASSWORD, account

from rca.api.main import create_app
from rca.db.pool import connect
from rca.orchestration.graph import make_checkpointer
from rca.services import user_cli
from rca.services.deps import build_deps
from rca.services.rca_service import RCAService

pytestmark = pytest.mark.integration
TICKET = {
    "title": "Access check",
    "symptom": "Pages time out",
    "severity": "SEV3",
    "reported_at": "2026-11-02T10:48:00Z",
}


@pytest.fixture(scope="module")
def client(settings, db_available) -> Iterator[TestClient]:
    """The API over the real database, with nobody signed in and the model off."""
    if not db_available:
        pytest.skip("database not reachable")

    def factory():
        """Build the service and a function that closes it and its pools."""
        deps = build_deps(settings, use_llm=False)
        pool, saver = make_checkpointer(settings)
        service = RCAService(deps, saver, default_run_mode="test")
        return service, lambda: (service.shutdown(), pool.close(), deps.close())

    with TestClient(create_app(factory), base_url="http://localhost") as c:
        yield c


def by(token: str) -> dict:
    """The header that signs a request in."""
    return {"headers": {"Authorization": f"Bearer {token}"}}


def listed(client: TestClient, token: str) -> set[str]:
    """The incidents someone sees, checked to be the same wherever they are counted."""
    answer = client.get("/incidents", **by(token))
    ids = {item["incident_id"] for item in answer.json()}
    board = client.get("/dashboard", **by(token)).json()
    assert int(answer.headers["x-total-count"]) == board["total"] == len(ids)
    assert {row["incident_id"] for row in board["incidents"]} == ids
    return ids


def drafts(client: TestClient, token: str) -> set[int]:
    """The learned-fix drafts someone sees."""
    return {draft["draft_id"] for draft in client.get("/kb-drafts", **by(token)).json()}


def test_members_see_their_own_and_assigned_incidents_and_leads_see_all(client, settings) -> None:
    path = "/incidents/INC-880001"
    with (
        account(settings) as (_, author),
        account(settings) as (helper_name, helper),
        account(settings, "lead") as (_, lead),
    ):
        assert listed(client, author) == listed(client, helper) == set()
        ticket = TICKET | {"incident_id": "INC-880001"}
        assert client.post("/incidents", json=ticket, **by(author)).status_code == 201
        assert listed(client, author) == {"INC-880001"} and listed(client, helper) == set()
        assert client.get(path, **by(helper)).status_code == 404
        everything = listed(client, lead)
        assert "INC-880001" in everything and len(everything) > 1

        # Whoever sees it may assign it, and only to an active account.
        to_helper = {"assigned_to": helper_name}
        assert client.post(f"{path}/assign", json=to_helper, **by(helper)).status_code == 404
        to_nobody_known = {"assigned_to": "no-such-one"}
        refused = client.post(f"{path}/assign", json=to_nobody_known, **by(author))
        assert refused.status_code == 422
        given = client.post(f"{path}/assign", json=to_helper, **by(author))
        assert given.json()["assigned_to"] == helper_name
        assert listed(client, helper) == listed(client, author) == {"INC-880001"}

        # The assignee can solve it, under their own name.
        done = {"status": "resolved", "version": 0, "comment": "restarted, pages load again"}
        changed = client.post(f"{path}/status", json=done, **by(helper))
        assert changed.json()["history"][-1]["changed_by"] == helper_name
        body = {"title": "Pages time out", "symptoms": "abc", "cause": "abc", "fix": "abc"}
        draft_id = client.post(f"{path}/kb-drafts", json=body, **by(helper)).json()["draft_id"]
        decision = f"/kb-drafts/{draft_id}/decision"
        assert client.post(decision, json={"decision": "reject"}, **by(helper)).status_code == 403
        assert draft_id in drafts(client, author) and draft_id in drafts(client, helper)

        # Taken away again, the incident and its draft are gone for them.
        # A member can hand back what they were given, too.
        client.post(f"{path}/assign", json={"assigned_to": None}, **by(helper))
        assert listed(client, helper) == set() and draft_id not in drafts(client, helper)
        with connect(settings, "owner") as conn:
            history = conn.execute(
                "SELECT assigned_to FROM app.incident_assignments WHERE incident_id = %s "
                "ORDER BY assignment_id",
                ("INC-880001",),
            ).fetchall()
        assert history == [(helper_name,), (None,)]


def test_the_oldest_waiting_draft_is_found_behind_a_hundred_newer_ones(client, settings) -> None:
    with account(settings) as (_, author), account(settings, "lead") as (_, lead):
        client.post("/incidents", json=TICKET | {"incident_id": "INC-880005"}, **by(author))
        with connect(settings, "owner") as conn:
            conn.execute(
                "INSERT INTO app.kb_drafts "
                "(incident_id, title, symptoms, cause, fix, status, created_by, created_at) "
                "SELECT 'INC-880005', 'Draft ' || n, 'abc', 'abc', 'abc', "
                "CASE n WHEN 0 THEN 'draft' ELSE 'rejected' END, 'ops-2', "
                "timestamptz '2099-01-01Z' + n * interval '1 minute' "
                "FROM generate_series(0, 100) AS n"
            )

        def titles(token: str, **params: object) -> tuple[list[str], int]:
            """The titles of one page of this incident's drafts, and how many there are."""
            params = {"incident_id": "INC-880005"} | params
            answer = client.get("/kb-drafts", params=params, **by(token))
            return [draft["title"] for draft in answer.json()], int(answer.headers["x-total-count"])

        first, total = titles(author)
        assert (len(first), first[0], total) == (100, "Draft 100", 101)
        assert titles(author, offset=100) == (["Draft 0"], 101)
        assert titles(author, limit=2, offset=1) == (["Draft 99", "Draft 98"], 101)
        assert titles(author, status="draft") == (["Draft 0"], 1)
        with account(settings) as (_, other):
            assert titles(other) == ([], 0)
        waiting = client.get("/kb-drafts", params={"status": "draft"}, **by(lead)).json()
        oldest = next(draft for draft in waiting if draft["incident_id"] == "INC-880005")
        decided = client.post(
            f"/kb-drafts/{oldest['draft_id']}/decision", json={"decision": "approve"}, **by(lead)
        )
        assert decided.status_code == 200 and titles(lead, status="draft") == ([], 0)
        for bad in ({"limit": 101}, {"limit": 0}, {"offset": -1}, {"incident_id": "x"}):
            assert client.get("/kb-drafts", params=bad, **by(lead)).status_code == 422


def new_for(client: TestClient, token: str) -> list[tuple[str, str]]:
    """The new assignments someone is told about, with who made them."""
    new = client.get("/me", **by(token)).json()["new_assignments"]
    return [(item["incident_id"], item["assigned_by"]) for item in new]


def test_a_new_assignment_is_listed_until_its_assignee_opens_it(client, settings) -> None:
    with (
        account(settings) as (helper_name, helper),
        account(settings) as (other_name, other),
        account(settings, "lead") as (lead_name, lead),
    ):
        ids = ["INC-880003", "INC-880004"]
        for incident_id in ids:
            client.post("/incidents", json=TICKET | {"incident_id": incident_id}, **by(lead))
            path = f"/incidents/{incident_id}/assign"
            client.post(path, json={"assigned_to": helper_name}, **by(lead))
        first = f"/incidents/{ids[0]}"
        assert new_for(client, helper) == [(ids[1], lead_name), (ids[0], lead_name)]
        client.post(f"{first}/seen", **by(lead))  # someone else opening it changes nothing
        assert len(new_for(client, helper)) == 2
        assert client.post(f"{first}/seen", **by(helper)).status_code == 204
        assert new_for(client, helper) == [(ids[1], lead_name)]

        # Given away and back, it is new again, and gone for the person it was taken from.
        client.post(f"{first}/assign", json={"assigned_to": other_name}, **by(lead))
        assert new_for(client, other) == [(ids[0], lead_name)]
        client.post(f"{first}/assign", json={"assigned_to": helper_name}, **by(lead))
        assert new_for(client, other) == []
        assert (ids[0], lead_name) in new_for(client, helper)

        # Nobody needs telling about what they gave themselves.
        client.post(f"{first}/assign", json={"assigned_to": lead_name}, **by(lead))
        assert new_for(client, lead) == []


def test_the_filter_lists_only_what_is_assigned_to_the_person_asking(client, settings) -> None:
    with account(settings) as (name, member), account(settings, "lead") as (_, lead):
        for number in (5, 6):  # both added by the member, one also assigned to them
            ticket = TICKET | {"incident_id": f"INC-88000{number}"}
            client.post("/incidents", json=ticket, **by(member))
        client.post("/incidents/INC-880006/assign", json={"assigned_to": name}, **by(lead))
        for token, expected in ((member, ["INC-880006"]), (lead, [])):
            mine = client.get("/incidents", params={"assigned_to_me": True}, **by(token))
            assert [item["incident_id"] for item in mine.json()] == expected
            assert mine.headers["x-total-count"] == str(len(expected))
        oldest = client.get("/incidents", params={"limit": 500}, **by(lead)).json()
        newest = client.get("/incidents", params={"newest_first": True, "limit": 3}, **by(lead))
        assert newest.json() == oldest[::-1][:3]


def test_a_member_cannot_read_or_review_a_run_of_someone_elses_incident(client, settings) -> None:
    with account(settings) as (_, author), account(settings) as (_, other):
        ticket = TICKET | {"incident_id": "INC-880002"}
        client.post("/incidents", json=ticket, **by(author))
        run_id = client.app.state.service.deps.repo.start_run("INC-880002", "test")
        assert client.get(f"/runs/{run_id}", **by(author)).status_code == 200
        unknown = "/runs/00000000-0000-4000-8000-000000000001"
        assert client.get(unknown, **by(author)).status_code == 404
        for answer in (
            client.get(f"/runs/{run_id}", **by(other)),
            client.get(f"/runs/{run_id}/evidence", **by(other)),
            client.post(f"/runs/{run_id}/review", json={"decision": "approved"}, **by(other)),
            client.post("/analyze", json={"incident_id": "INC-880002"}, **by(other)),
        ):
            assert answer.status_code == 404


def test_registering_and_signing_in_and_out(client, settings) -> None:
    with account(settings) as (name, _):
        taken = client.post("/register", json={"username": name.upper(), "password": PASSWORD})
        reserved = client.post("/register", json={"username": "rca-eval", "password": PASSWORD})
        assert taken.status_code == reserved.status_code == 409
        wrong = client.post("/sign-in", json={"username": name, "password": "not the password"})
        unknown = client.post("/sign-in", json={"username": "no-such-one", "password": PASSWORD})
        assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()
        good = client.post("/sign-in", json={"username": name.upper(), "password": PASSWORD})
        token = good.json()["token"]
        assert client.get("/me", **by(token)).json() == {
            "username": name,
            "role": "member",
            "new_assignments": [],
        }
        with connect(settings, "owner") as conn:
            stored = str(conn.execute("SELECT * FROM app.sessions").fetchall())
            stored += str(conn.execute("SELECT * FROM app.users").fetchall())
        assert token not in stored and PASSWORD not in stored
        assert client.post("/sign-out", **by(token)).status_code == 204
        assert client.get("/me", **by(token)).status_code == 401


def test_a_session_ends_when_it_expires_or_the_account_is_switched_off(client, settings) -> None:
    with account(settings) as (name, token), account(settings, "lead") as (_, lead):
        assert client.get("/me", **by(token)).status_code == 200
        with connect(settings, "owner", autocommit=True) as conn:
            conn.execute(
                "UPDATE app.sessions SET expires_at = now() - interval '1 second' "
                "WHERE username = %s",
                (name,),
            )
        assert client.get("/me", **by(token)).status_code == 401
        credentials = {"username": name, "password": PASSWORD}
        token = client.post("/sign-in", json=credentials).json()["token"]
        client.post(f"/users/{name}", json={"active": False}, **by(lead))
        assert client.get("/me", **by(token)).status_code == 401
        assert client.post("/sign-in", json=credentials).status_code == 401


def test_a_role_change_applies_at_once_and_the_last_lead_stays(client, settings) -> None:
    with account(settings) as (name, token), account(settings, "lead") as (lead_name, lead):
        names = client.get("/users", **by(token)).json()
        assert {"username": lead_name, "active": True} in names
        assert all(set(person) == {"username", "active"} for person in names)
        client.post(f"/users/{name}", json={"role": "lead"}, **by(lead))
        team = client.get("/users", **by(token))
        assert team.status_code == 200 and "password_hash" not in team.text
        client.post(f"/users/{name}", json={"role": "member"}, **by(lead))
        assert [u["username"] for u in team.json() if u["role"] == "lead" and u["active"]] == (
            sorted([name, lead_name])
        ), "another lead was left in rca_test, so the last-lead rule cannot be checked"
        for change in ({"role": "member"}, {"active": False}):
            refused = client.post(f"/users/{lead_name}", json=change, **by(lead))
            assert refused.status_code == 409
        assert client.post("/users/no-such-one", json={}, **by(lead)).status_code == 404


def test_changing_your_own_password_ends_the_other_sessions(client, settings) -> None:
    with account(settings) as (name, token), account(settings) as (_, colleague):
        old = {"username": name, "password": PASSWORD}
        new = {"username": name, "password": "a different password"}
        other = client.post("/sign-in", json=old).json()["token"]

        def change(current: str, wanted: str) -> int:
            """The status of a change made in the first session."""
            body = {"current_password": current, "new_password": wanted}
            return client.post("/me/password", json=body, **by(token)).status_code

        assert change("not the password", new["password"]) == 403
        assert change(PASSWORD, "too short") == 422
        assert client.get("/me", **by(other)).status_code == 200  # a refusal changes nothing
        assert change(PASSWORD, new["password"]) == 204
        assert client.get("/me", **by(token)).status_code == 200
        assert client.get("/me", **by(other)).status_code == 401
        assert client.get("/me", **by(colleague)).status_code == 200
        assert client.post("/sign-in", json=old).status_code == 401
        assert client.post("/sign-in", json=new).status_code == 200


def test_the_command_makes_a_lead_and_resets_a_password(
    client, settings, monkeypatch, capsys
) -> None:
    with account(settings) as (name, token):
        user_cli.main(["make-lead", name])
        assert client.get("/me", **by(token)).json()["role"] == "lead"
        monkeypatch.setattr(user_cli.getpass, "getpass", lambda prompt: "a different password")
        user_cli.main(["reset-password", name])
        assert "a different password" not in capsys.readouterr().out
        assert client.get("/me", **by(token)).status_code == 401
        new = {"username": name, "password": "a different password"}
        assert client.post("/sign-in", json=new).status_code == 200
        with pytest.raises(SystemExit, match="no account"):
            user_cli.main(["make-lead", "no-such-one"])


def test_no_other_role_can_read_accounts_or_set_a_password(connect_as) -> None:
    owner = connect_as("owner")
    for role in ("rca_agent_ro", "rca_eval"):
        for table in ("app.users", "app.sessions"):
            query = "SELECT has_table_privilege(%s, %s, 'SELECT')"
            assert not owner.execute(query, (role, table)).fetchone()[0], (role, table)
    can_set = "SELECT has_column_privilege(%s, 'app.users', 'password_hash', 'UPDATE')"
    allowed = ("rca_app", "rca_agent_ro", "rca_eval")
    assert [owner.execute(can_set, (role,)).fetchone()[0] for role in allowed] == [
        True,
        False,
        False,
    ]


def test_every_access_change_has_a_row_with_who_made_it(client, settings) -> None:
    with account(settings) as (name, _), account(settings, "lead") as (lead_name, lead):
        for change in ({"role": "lead"}, {"role": "lead"}, {"role": "member", "active": False}):
            assert client.post(f"/users/{name}", json=change, **by(lead)).status_code == 200
        user_cli.main(["make-lead", name])
        with connect(settings, "owner") as conn:
            rows = conn.execute(
                "SELECT old_role, new_role, old_active, new_active, changed_by "
                "FROM app.user_changes WHERE username = %s ORDER BY change_id",
                (name,),
            ).fetchall()
        assert rows == [
            ("member", "lead", True, True, lead_name),  # sent twice, changed once
            ("lead", "member", True, False, lead_name),
            ("member", "lead", False, True, "rca-user"),
        ]


def test_a_person_past_the_daily_limit_is_refused_and_others_are_not(
    client, settings, monkeypatch
) -> None:
    service = client.app.state.service
    monkeypatch.setattr(service.deps.settings, "runs_per_user_per_day", 1)
    # The limit is for the model's allowance. The graph was built without a model and stays so.
    monkeypatch.setattr(service, "deps", replace(service.deps, gateway=object()))
    with account(settings) as (name, token), account(settings) as (_, other):
        own, second = ("INC-880031", "INC-880032")
        for incident_id, who in ((own, token), (second, other)):
            body = TICKET | {"incident_id": incident_id}
            assert client.post("/incidents", json=body, **by(who)).status_code == 201
        with connect(settings, "owner") as conn:  # one from the minute before the last reset
            conn.execute(
                "INSERT INTO app.analysis_runs (run_id, incident_id, run_mode, status, started_by, "
                "started_at) VALUES (gen_random_uuid(), %s, 'test', 'completed', %s, "
                "date_trunc('day', now(), 'America/Los_Angeles') - interval '1 minute')",
                (own, name),
            )
        first = client.post("/analyze", json={"incident_id": own}, **by(token))
        assert first.status_code == 202
        [future.result(60) for future in list(service._futures)]
        refused = client.post("/analyze", json={"incident_id": own}, **by(token))
        assert refused.status_code == 429 and "1 analysis" in refused.json()["error"]
        assert 0 < int(refused.headers["retry-after"]) <= 25 * 3600
        assert client.post("/analyze", json={"incident_id": second}, **by(other)).status_code == 202
        with connect(settings, "owner") as conn:
            stored = conn.execute(
                "SELECT started_by FROM app.analysis_runs WHERE incident_id = %s", (own,)
            ).fetchall()
        assert stored == [(name,), (name,)]
        [future.result(60) for future in list(service._futures)]
        service.start_run(own, wait=True)  # the evaluation names nobody and is not limited
