"""Who is signed in, who an incident is assigned to, and the leads' Team page."""

from collections.abc import Callable

import streamlit as st

from rca.ui.api_client import api, error_message
from rca.ui.sign_in import password_problem
from rca.ui.style import TEAL
from rca.ui.text import label_safe, local_time

ROLES = {"member": "Member", "lead": "Lead"}
NOBODY = "Nobody"
# A form, because a link could be followed from another site. It looks like the link it replaced.
SIGN_OUT = (
    '<form method="post" action="/sign-out" target="_self"><button style="padding: 0; border: 0; '
    f"background: none; font: inherit; color: {TEAL}; text-decoration: underline; "
    'cursor: pointer">Sign out</button></form>'
)
SAVED_KEY = "team_saved"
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
    """In the sidebar: who is signed in, changing their password, and the way out."""
    st.sidebar.caption(f"Signed in as {label_safe(user['username'])} ({ROLES[user['role']]})")
    with st.sidebar.expander("Change password"):
        _change_password()
    st.sidebar.html(SIGN_OUT)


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
        st.caption(f"And {len(new) - NOTICE_ROWS} more: turn on **Only assigned to me**.")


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
    """Who the incident is assigned to; a lead can change it."""
    now = incident.get("assigned_to")
    if user["role"] != "lead":
        st.caption(f"Assigned to {label_safe(now or 'nobody')}")
        return
    response = api("GET", "/users")
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the team."))
        return
    names = [person["username"] for person in response.json() if person["active"]]
    # Someone switched off since stays visible until the incident is given to another person.
    choices = [None, *names, *([now] if now and now not in names else [])]
    choice_box, button_box, _ = st.columns([3, 1, 3], vertical_alignment="bottom")
    chosen = choice_box.selectbox(
        "Assigned to",
        choices,
        index=choices.index(now),
        format_func=lambda name: name or NOBODY,
        help="This person can see and solve the incident. So can whoever added it, and all leads.",
        key=f"assign-{incident['incident_id']}-{now}",
    )
    if button_box.button("Assign", disabled=chosen == now):
        path = f"/incidents/{incident['incident_id']}/assign"
        saved = api("POST", path, json={"assigned_to": chosen})
        if saved is not None and saved.status_code == 200:
            st.session_state[SAVED_KEY] = f"Assigned to {chosen or 'nobody'}"
            st.rerun()
        st.error(error_message(saved, "The incident was not assigned. Please try again."))


def show_saved() -> None:
    """Say what the last click saved, once."""
    saved = st.session_state.pop(SAVED_KEY, None)
    if saved:
        st.toast(label_safe(saved))


def render_page() -> None:
    """The Team page: every account, and a form to change one."""
    st.title("Team", anchor=False)
    st.caption(
        "Members see the incidents they added or are assigned to. Leads see every incident, "
        "assign them, approve learned fixes and manage this page. New accounts are members."
    )
    response = api("GET", "/users")
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the team."))
        return
    people = {person["username"]: person for person in response.json()}
    st.dataframe(
        [
            {
                "Username": name,
                "Role": ROLES[person["role"]],
                "Can sign in": person["active"],
                "Registered on": local_time(person["created_at"]),
            }
            for name, person in people.items()
        ],
        hide_index=True,
        width="stretch",
    )
    st.subheader("Change an account", anchor=False)
    name = st.selectbox("Username", list(people), key="team-person")
    person = people[name]
    # The saved values are in the key, so the form starts from them again after each change.
    with st.form(f"team-{name}-{person['role']}-{person['active']}"):
        role = st.radio(
            "Role",
            list(ROLES),
            index=list(ROLES).index(person["role"]),
            format_func=ROLES.get,
            horizontal=True,
        )
        active = st.checkbox(
            "Can sign in",
            value=person["active"],
            help="Switching this off signs the person out at once. Their incidents stay.",
        )
        submitted = st.form_submit_button("Save", type="primary")
    if not submitted:
        return
    saved = api("POST", f"/users/{name}", json={"role": role, "active": active})
    if saved is not None and saved.status_code == 200:
        st.session_state[SAVED_KEY] = f"Saved: {name}"
        st.rerun()
    st.error(error_message(saved, "The account was not changed. Please try again."))
