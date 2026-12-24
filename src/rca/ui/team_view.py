"""Who is signed in, who an incident is assigned to, and the leads' Team page."""

from collections.abc import Callable

import streamlit as st

from rca.ui.api_client import api, error_message
from rca.ui.sign_in import password_problem
from rca.ui.style import TEAL
from rca.ui.text import label_safe, short_time

ROLES = {"member": "Member", "lead": "Lead"}
NOBODY = "Nobody"
# A form, because a link could be followed from another site. It looks like the link it replaced.
SIGN_OUT = (
    '<form method="post" action="/sign-out" target="_self"><button style="padding: 0; border: 0; '
    f"background: none; font: inherit; color: {TEAL}; text-decoration: underline; "
    'cursor: pointer">Sign out</button></form>'
)
CAN_SIGN_IN = "Can sign in"
SAVED_KEY = "team_saved"
SAVES_KEY = "team_saves"  # how often the table was saved
JUST_SEEN_KEY = "new_assignment_open"  # the newly assigned incident on screen, if any
NOTICE_SECONDS = 30
NOTICE_ROWS = 5  # so a long list does not push the picker off the screen


def signed_in() -> dict | None:
    """The signed-in person as {username, role}; draws why there is none and returns None."""
    response = api("GET", "/me")
    if response is not None and response.status_code == 200:
        return response.json()
    if response is not None and response.status_code == 401:
        st.subheader("You are signed out", anchor=False)
        st.markdown('<a href="/sign-in" target="_self">Sign in</a>', unsafe_allow_html=True)
    else:
        st.error(error_message(response, "The app could not check who you are."))
    return None


def account_box(user: dict) -> None:
    """The menu under the person's name in the sidebar: their password, and the way out."""
    name = label_safe(user["username"])
    with st.sidebar.popover(name, icon=":material/account_circle:", width="stretch"):
        st.caption(f"Signed in as {name} ({ROLES[user['role']]})")
        with st.expander("Change password"):
            _change_password()
        st.html(SIGN_OUT)


def _change_password() -> None:
    """A form for a new password; the current one is asked for and other sessions end."""
    with st.form("change-password", clear_on_submit=True, border=False):
        current = st.text_input(
            "Current password", type="password", autocomplete="current-password"
        )
        new = st.text_input("New password", type="password", autocomplete="new-password")
        again = st.text_input("New password again", type="password", autocomplete="new-password")
        submitted = st.form_submit_button("Save password")
    if not submitted:
        return
    problem = password_problem(new, again)
    if problem:
        st.error(problem)
        return
    body = {"current_password": current, "new_password": new}
    saved = api("POST", "/me/password", json=body)
    if saved is not None and saved.status_code == 204:
        st.session_state[SAVED_KEY] = "Your password is changed. Other sign-ins have ended."
    else:
        st.error(error_message(saved, "The password was not changed. Please try again."))


@st.fragment(run_every=NOTICE_SECONDS)
def new_assignments(open_incident: Callable[[str], None]) -> None:
    """The incidents given to this person that they have not opened, checked on a timer."""
    response = api("GET", "/me")
    if response is None or response.status_code != 200:
        return  # the page itself says why
    new = response.json()["new_assignments"]
    if not new:
        return
    st.info(f"{len(new)} new incident{'s' if len(new) != 1 else ''} assigned to you")
    for item in new[:NOTICE_ROWS]:
        label = label_safe(f"{item['incident_id']} · {item['title']}")
        if st.button(label, key=f"new-{item['incident_id']}", width="stretch"):
            open_incident(item["incident_id"])
    if len(new) > NOTICE_ROWS:
        st.caption(
            f"And {len(new) - NOTICE_ROWS} more: turn on **Only assigned to me** "
            "on the Incidents page."
        )


def mark_seen(incident: dict, user: dict) -> None:
    """Say that the open incident is newly assigned, and take it off the list of new ones."""
    incident_id = incident["incident_id"]
    for item in user["new_assignments"]:
        if item["incident_id"] == incident_id:
            st.session_state[JUST_SEEN_KEY] = item
            api("POST", f"/incidents/{incident_id}/seen")  # if this fails it stays listed
    just_seen = st.session_state.get(JUST_SEEN_KEY)
    if just_seen and just_seen["incident_id"] == incident_id:
        st.info(f"New: {label_safe(just_seen['assigned_by'])} assigned this incident to you.")
    else:
        st.session_state.pop(JUST_SEEN_KEY, None)


def assignment(incident: dict, user: dict) -> None:
    """Choose who the incident is assigned to."""
    now = incident.get("assigned_to")
    response = api("GET", "/users")
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the team."))
        return
    names = [person["username"] for person in response.json() if person["active"]]
    # Someone switched off since stays visible until the incident is given to another person.
    choices = [None, *names, *([now] if now and now not in names else [])]
    choice_box, button_box, mine_box, _ = st.columns([4, 2, 3, 1], vertical_alignment="bottom")
    chosen = choice_box.selectbox(
        "Assigned to",
        choices,
        index=choices.index(now),
        format_func=lambda name: name or NOBODY,
        help="This person can see and solve the incident. So can whoever added it, and all leads. "
        "A member who gives away an incident they did not add no longer sees it.",
        key=f"assign-{incident['incident_id']}-{now}",
    )
    if button_box.button("Assign", disabled=chosen == now, width="stretch"):
        assign(incident["incident_id"], chosen)
    if now != user["username"] and mine_box.button("Assign to me", width="stretch"):
        assign(incident["incident_id"], user["username"])


def assign(incident_id: str, username: str | None) -> None:
    """Give the incident to this person (None: to nobody) and draw the page again."""
    saved = api("POST", f"/incidents/{incident_id}/assign", json={"assigned_to": username})
    if saved is not None and saved.status_code == 200:
        st.session_state[SAVED_KEY] = f"Assigned to {username or 'nobody'}"
        st.rerun()
    st.error(error_message(saved, "The incident was not assigned. Please try again."))


def show_saved() -> None:
    """Say what the last click saved, once."""
    saved = st.session_state.pop(SAVED_KEY, None)
    if saved:
        st.toast(label_safe(saved))


def render_page() -> None:
    """The Team page: every account in one table, where a role or access is changed."""
    st.title("Team", anchor=False)
    st.caption(
        "Members see the incidents they added or are assigned to, and can assign those. Leads see "
        "and assign every incident, approve learned fixes and manage this page. New accounts are "
        "members."
    )
    response = api("GET", "/users")
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the team."))
        return
    people = response.json()
    names = tuple(person["username"] for person in people)
    # Edits are kept by row number. The names and the saves are in the key, so a new account or a
    # save starts the table again and no edit can move to another person.
    saves = st.session_state.get(SAVES_KEY, 0)
    rows = st.data_editor(
        [
            {
                "Username": person["username"],
                "Role": ROLES[person["role"]],
                CAN_SIGN_IN: person["active"],
                "Registered": short_time(person["created_at"]),
            }
            for person in people
        ],
        column_config={
            "Role": st.column_config.SelectboxColumn(options=list(ROLES.values()), required=True),
            CAN_SIGN_IN: st.column_config.CheckboxColumn(required=True),
        },
        disabled=["Username", "Registered"],
        hide_index=True,
        width="stretch",
        key=f"team-table-{saves}-{hash(names)}",
    )
    changes = account_changes(people, rows)
    st.caption(
        "Switching off “Can sign in” signs the person out at once. Their incidents stay."
        if not changes
        else f"Not saved yet: {label_safe(', '.join(changes))}"
    )
    if st.button("Save changes", type="primary", disabled=not changes):
        _save_accounts(changes)


def account_changes(people: list[dict], rows: list[dict]) -> dict[str, dict]:
    """The accounts whose role or access was edited in the table, as POST /users/{name} takes it."""
    codes = {label: code for code, label in ROLES.items()}
    changes = {}
    for person, row in zip(people, rows, strict=True):
        wanted = {"role": codes[row["Role"]], "active": row[CAN_SIGN_IN]}
        if wanted != {"role": person["role"], "active": person["active"]}:
            changes[person["username"]] = wanted
    return changes


def _save_accounts(changes: dict[str, dict]) -> None:
    """Send the changes one by one; stop at the first one refused and say which it was."""
    for name, body in changes.items():
        saved = api("POST", f"/users/{name}", json=body)
        if saved is None or saved.status_code != 200:
            problem = error_message(saved, "The account was not changed. Please try again.")
            st.error(f"{label_safe(name)}: {problem}")
            return
    st.session_state[SAVES_KEY] = st.session_state.get(SAVES_KEY, 0) + 1
    st.session_state[SAVED_KEY] = f"Saved: {', '.join(changes)}"
    st.rerun()
