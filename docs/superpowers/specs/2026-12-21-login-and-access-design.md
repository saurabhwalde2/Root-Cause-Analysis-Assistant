# Login and access: design

Status: approved and built on 2026-12-21. Differences from this plan are in TASK.md.

## Why

The app is for a support team. Today anyone who can open it sees and changes every incident, and
the name on an update is typed by hand. Each person should see only their own tickets, and team
leads should be able to assign tickets and solve them for others.

## Who can do what

| | Member | Lead |
|---|---|---|
| Sees | tickets they created or are assigned to | every ticket |
| Adds, analyses, reviews and updates | the tickets they see | every ticket |
| Dashboard | counts and list of their tickets | everything |
| Assigns a ticket | no | yes |
| Learned-fix drafts | writes and sees those of their tickets | sees, approves and rejects all |
| Published learned fixes | yes, shared by everyone | yes |
| Team page: role, switch an account off or on | no | yes |

- A new account is always a member.
- The creator keeps access when a ticket is assigned to someone else. A former assignee loses it.
- A ticket someone may not see is answered with "not found", so its existence is not confirmed.
  One exception: adding a ticket with a number that is taken still says it is taken.
- The last active lead cannot be demoted or switched off.
- Existing incidents have no creator or assignee, so only leads see them until they are assigned.

## Approaches

1. **Own sign-in pages with a browser cookie (recommended).** Sign in and Register are small pages
   served by the UI. The cookie cannot be read by scripts, and a refresh or shared link works.
2. Forms drawn by Streamlit only. Less code, but every refresh or new tab signs the user out.
3. Google or Microsoft sign-in. No passwords to look after, but it needs an outside account and
   the credentials would not be in our database, which the owner asked for.

## How it works

- **Account:** username (3 to 40 letters, digits, `.`, `_`, `-`; upper and lower case are the
  same) and a password of at least 12 characters. No email address is stored.
- **Password:** stored as a salted `scrypt` hash (Python standard library, no new dependency).
- **Session:** a random token in an HttpOnly, SameSite cookie. The database holds only its hash.
  It ends after 12 hours, on sign-out, on a password change, or when the account is switched off.
- **Server checks:** every API address except health, register and sign-in needs a session. The
  service filters by user in one place, so a page cannot forget to. `/docs` is switched off.
- **Names:** `reviewer`, `changed_by`, `created_by` and `decided_by` come from the session. The API
  stops accepting them, and the "Your name" box goes away.
- **Limits:** the POST limit counts per user. Sign-in attempts are limited per username, and
  registrations overall. A wrong username and a wrong password get the same answer.
- **First lead:** register on the page, then run `rca-user make-lead <username>`. A forgotten
  password is reset with `rca-user reset-password <username>`, which asks for it without showing it.

## Screens

```
Sign in                      Incident (lead)                 Team (lead)
Username [__________]        INC-2004  VPN sign-in fails     Name     Role      Active
Password [__________]        Assigned to [ nobody  v ]       sam-01   Lead      yes
[ Sign in ]                  Is it fixed?  Not fixed yet     lee-02   Member    yes
New here? Register           [ Analyze incident ]
```

The sidebar shows who is signed in and a Sign out link.

## Changes that need approval (CLAUDE.md)

- **Schema, migration 0010:** new tables `app.users`, `app.sessions` and
  `app.incident_assignments` (who assigned what to whom, append-only), and nullable `created_by`
  and `assigned_to` on `app.incidents`. No existing row is changed or deleted.
- **API:** new addresses to register, sign in, sign out, list users, change a user and assign a
  ticket. All others now need a session, and the typed name fields are gone.
- **Files:** a UI entry file for the sign-in pages, an accounts service, a Team page and the
  `rca-user` command. No new dependency or environment variable.
- **Project rules:** REQUIREMENTS.md lists authentication as out of scope; that line, SECURITY.md
  and the other docs change with the code.
- **Rollback:** go back to the old code. The new tables and columns can stay, the old code ignores
  them; the migration file lists the statements that drop them.

## Not included

- Password reset by email, two-step sign-in, separate companies.
- HTTPS. The app stays on this computer only; it needs HTTPS before others open it over a network.
- A report still quotes logs and known problems of shared systems. Access is per ticket, not per
  log line.

## Verification

- For every API address: no session gives 401, another member's ticket gives 404, and lead-only
  actions give 403. A test fails if a new address has no check.
- Expired, signed-out and switched-off sessions are refused. No password or token reaches the logs
  or an API answer.
- The existing suite on the host and in Docker, then two accounts tried in a browser on `rca_test`.
