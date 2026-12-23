# User guide

How to use the RCA Assistant, step by step, written so you can walk an engineer through it. Each step says what to do, what you will see, and the point to make. Setting the system up is covered in the [README](../README.md#7-set-up); the 10-minute demo running order is in [demo_script.md](demo_script.md).

## 0. Start the system

In PowerShell, from the project folder:

```powershell
docker compose up -d db api ui
Invoke-RestMethod http://127.0.0.1:8000/health
```

You want `status: ok`, `db: True` and `llm: True`. Then open http://127.0.0.1:8501 and sign in.

**First time:** choose **Register** and pick a username (3 to 40 letters, numbers, dots, dashes or underscores) and a password of at least 12 characters. You are signed in straight away, as a member. To see the demo incidents you need to be a lead, so run this once with your username, then reload the page:

```powershell
docker compose --profile seed run --rm seed rca-user make-lead <username>
```

A sign-in lasts 12 hours. **Sign out** is in the sidebar, under your username. **Change password**, just above it, asks for your current password and signs you out everywhere else. If you forgot the password, ask whoever runs the app to reset it.

**Point to make:** everything runs on this one machine: a database, an API that runs the agents, and this web page. The only thing that leaves the machine is masked text sent to the Gemini model.

## 1. Check the status in the sidebar

At the top of the sidebar you will see one of these:

| Message | Meaning |
|---|---|
| AI model on: *N* AI requests left today ... The count resets on ... | Gemini is connected; this much of today's quota is left |
| AI model off: reports are still made, from the logs and known problems only. | no API key configured; reports still work, built without the model |
| Today's AI allowance is used up. | the same as model off until the quota resets |
| The database is not answering / The app's server is not answering | something is down; run the start command again |

**Point to make:** the model is optional. If it is unavailable, every agent has a rule-based path, so a run always ends with a report.

Your username and role are above that message. The username goes on your reviews, status changes and learned fixes.

## 1a. Members and leads

A **member** sees the incidents they added and the ones assigned to them, on every page. On those they can do everything in this guide: analyze, review, say it is fixed. A **lead** sees all incidents and also:

- assigns one: open it, choose a person in **Assigned to** and press **Assign**. That person then sees it, and whoever had it before no longer does, unless they added it. Choose *Nobody* to take it back.
- approves or rejects learned fixes.
- opens the **Team** page to make someone a lead or a member, or to switch off **Can sign in** when they leave. The last lead cannot be changed until there is another.

When a lead assigns you an incident, a notice appears in the sidebar on every page, within 30 seconds if the app is already open. Press the incident in it to open it; it then leaves the notice. **Only assigned to me**, above the incident list, hides the rest of the list. It does not change the Dashboard.

**Point to make:** the check is made on the server, so a copied link to someone else's incident says it was not found.

## 2. Pick an incident

Choose a ticket in the **Incident** list in the sidebar. Each line shows the ID, severity and title; these are synthetic internal IT incidents (network, security, sign-in, laptops, email, files and printing; see [IT_DATASET.md](IT_DATASET.md)). Good ones to show:

- **INC-2004**: MFA prompts stop arriving, and VPN sign-in fails with them. The cause is a key rotated in the MFA service shortly before. It shows the assistant tracing a failure back to where it started and linking it to a change.
- **INC-2118**: a password attack locks many staff out of their accounts. It shows a security incident, where nothing is broken.
- **INC-2655**: the web proxy runs out of network ports, which no document describes. It shows the assistant answering UNKNOWN and asking for a person instead of guessing.
- **INC-2567**: shared drives and the VPN refuse logins, and the error codes point at a full connection pool. The real cause is an expired directory certificate, stated only in a log line with no error code. Matching codes alone gets this one wrong.

These numbers are for the 15-day demo data (62 incidents). Loading another size gives the same numbers to different problems.

The top of the page shows the ticket: ID, title, severity, when it was reported and the services named in it. Times are in India time unless `DISPLAY_TIMEZONE` sets another zone. The report time is followed by the UTC time, which tickets often use. Long titles are cut off in the list, so the full title is shown under it. **What users are seeing** is the text of the ticket.

An incident that was analysed before opens with its latest saved report, and the button then says **Analyze again**. The page address names the incident, so you can share it. On the **Dashboard**, tick the box at the start of a row in **List of incidents** to open that incident. With more than 500 incidents the list has pages, newest first; the filters search the page you are on.

## 2a. Say whether it is fixed

Under the ticket is the **Is it fixed?** box: **Not fixed yet**, **Being worked on** or **Fixed** (stored as open, in progress and resolved). Only a person can say a problem is fixed: the assistant never applies fixes. The dashboard counts what is set here.

1. Open **Update this** and choose what is happening now: **Someone is working on it**, **It's fixed**, **It's broken again (reopen)** (from Fixed) or **Nobody is working on it**.
2. For **It's fixed**, answer *How did you confirm it's fixed?* The list holds the checks from the report's *How to confirm it's fixed*, if the incident was analysed on this page. Otherwise choose *I checked it another way* and describe it in the note. A critical (SEV1) incident always needs a note.
3. Press **Save**. The badge changes at once, and the dashboard shows it the next time it loads (it refreshes itself every 10 seconds).

**Past updates** lists every change with who, when, how it was confirmed and the note. If someone else updated the incident after you opened the page, you are told so; reload and try again.

Once an incident is **Fixed**, **Save this as a known problem** appears under the box. It is filled in from the ticket, the report (if the incident was analysed on this page; a reviewer's correction replaces the report's cause and starting system) and the note you saved with **It's fixed**; correct anything that is wrong and press **Save as a draft**. The draft waits on the **Learned fixes** page in the sidebar, where a person presses **Approve** or **Reject**. Each group there shows 25 fixes at a time; choose another page above the list to reach older ones. Approved fixes join the knowledge base when whoever runs the system publishes them (`rca-kb-learn`), unless the incident was reopened since, in which case the fix waits until it is fixed again; after that the assistant can find the fix for similar incidents and cites it as a *Learned fix* `LRN-0001`.

**Point to make:** this is the input, what an on-call engineer would write in a ticket. The assistant reads the logs from 30 minutes before to 10 minutes after the reported time, and further back (up to 6 hours) if errors were already under way.

## 3. Press Analyze incident

A progress box, **Reading the system logs…**, lists each step as it finishes, for example:

```
Read the ticket (0.0 seconds)
Read the logs (2.1 seconds)
Found where it failed first (0.3 seconds)
Searched known problems (0.4 seconds)
Wrote the report (3.8 seconds)
Checked the report against the evidence (1.2 seconds)
```

**Traced how it spread**, **Looked for recent changes** and **Searched again, more widely** appear only when their trigger fires. A run usually takes 5 to 40 seconds, mostly waiting on the model's rate limit. It ends with one of:

- **Analysis finished**;
- **Analysis finished: a person needs to check the report**: a person must check it before anyone acts on it;
- **The analysis could not finish**, with the reason.

**Point to make:** a fixed workflow runs each agent in turn, with nobody steering it. The agents do not talk to each other; they read and write one shared case file. The model writes the explanation; finding the failing service and searching the knowledge base are plain code.

## 4. Read the verdict

At the top of the result:

- **Most likely cause** in plain words (for example "An outside provider is too slow") and a short summary. With no log lines for the reported time it says *No logs found for this time*;
- **Where it started**: the origin service;
- **How sure the assistant is** (the confidence): *Low*, *Medium* or *High*, with what it means underneath. *Low* is a score under 0.6 (the default of `REVIEW_CONFIDENCE`), and a person must check the report. *High* is 0.9 or more. It is the assistant's own estimate and not a measured chance of being right: a *High* answer can still be wrong, and *Low* often means that no known problem matched;
- **Type of problem**: the cause category's name; hover for the category code;
- warnings, if any: *Please have a person check this report before anyone acts on it, because ...*, with the reasons in plain words (for example *the assistant is not sure enough of its answer*, *the cause is not known*, *this is a critical (SEV1) incident*, *the AI's answer was not fact-checked*, or *the report says it started in X, but the logs point to Y*); a note saying why the AI model was not used (no logs, no AI requests left, or no answer) and where the cause came from; or *A backup AI model wrote part of this report*.

**Point to make:** the evidence limits the confidence, whatever the model says. It is capped when no document matches, when the error code is in no document, or when the failure pattern is unclear.

## 5. Tab: What to do

- **Suggested steps to fix it**, in order. Each has **Where** (the service or setting), **How** (the concrete change), **How to check**, a risk level, and where it comes from:
  - *Taken from* a document, for example *Known issue KI-101 "Wi-Fi clients get no address: DHCP scope exhausted after a lease time change", Resolution section*;
  - *Standard first check* (grey): a fixed check written by rules, used when there were no logs;
  - *AI suggestion, not from any document* (orange): the AI's own idea, so read it with more care;
  - *Not backed by the evidence* (red): the fact check found nothing in the logs or documents behind this step.
- **How to confirm it's fixed**: checks after the fix (hidden when there are none). These are the choices offered when you mark the incident fixed.
- **Team to contact**: the team that owns the origin service.
- **Why the assistant thinks this**: the reasoning, one sentence at a time, each followed by its sources in plain words.
- **Other possible causes it considered**, if any.

**Point to make:** these are suggestions only; the assistant never runs anything. Each fix step names the runbook or known issue it came from, so you can open the source.

## 6. Tab: How it worked this out

One panel per agent step, in the order they ran, named for what it did (*Read the logs*, *Found where it failed first*, *Checked the report against the evidence* and so on). Each says what it **Checked** and what it **Found**, with its time and model calls:

- **Read the ticket**: the log window it chose;
- **Read the logs**: error groups per service, services that became slow, notes from the model, and how many lines were hidden from the model because they looked like instructions;
- **Found where it failed first**: the first failure in each service, as a timeline;
- **Traced how it spread** or **Looked for recent changes**: only if they ran;
- **Searched known problems** (and **Searched again, more widely**): the documents found, and whether they were close enough to name a cause;
- **Wrote the report** and **Checked the report against the evidence**: what was written, and any citation that was never retrieved or claim that was not supported;
- **A person checked it**, if the run paused: the reviewer's decision.

**Point to make:** you can see how it reached the answer and which steps used the model.

## 7. Tab: Supporting evidence

- **Log lines**: the cited lines, always including where each service first failed, with time, service, level, error code and message;
- **Documents**: the knowledge-base passages, with type, title and section;
- **Changes**: deploys or configuration changes shortly before the first error;
- **Everything the knowledge search returned**: the exact search text and every hit.

Personal data shows as `[hidden email 3fa2c1]`; it was replaced before it was stored. The same code always stands for the same value.

**Point to make:** every claim in the report points at something on this tab, and the fact checker removes any citation the run did not retrieve.

## 8. Tab: Check the report

1. If the run is waiting, read *A person needs to check this report before anyone acts on it, because:*.
2. Answer *Is this report right?*:
   - **Looks right**: the cause and the suggested fix make sense (approved);
   - **Partly wrong**: choose *What actually caused it* and/or *Which system it started in*. You must change at least one, or the form refuses it (corrected);
   - **Not useful**: the report is wrong or does not help (rejected).
3. Optionally judge each suggested step: **Good** (it was right, or it worked), **Wrong** (it would not help or is unsafe) or **Not tried**, with a short reason. Leave a step on **Not judged** to say nothing about it.
4. Add a note if you like, then press **Save: looks right**, **Save my correction** or **Save: not useful**.

A paused run then completes. Earlier answers are listed with who gave them and when, and the steps judged. Once a report has an answer, the form is hidden; turn on **Change this answer** to record a new one. If someone else reviewed the report after you opened it, your answer is not saved: the page shows theirs and keeps what you typed. Save again only if you want to change their answer.

The review is about the diagnosis. If your comment says the incident is resolved, still in progress or not resolved (for example "recovered after the rollback"), the page offers to set the incident status to match. Nothing changes until you press the button, so "not resolved yet" never closes an incident by accident.

**Point to make:** the human decision is stored with the run, so we can measure where the assistant is right or wrong.

## 9. Add your own incident (optional)

In the sidebar, open **Add an incident** and fill in **Incident number** (for example `INC-5001`, or just `5001`), **Short title**, **What are users seeing?**, **Severity**, **Date reported**, **Time reported (IST)** and **Affected systems**, then press **Add incident**. The new incident opens; analyse it the same way. If something is missing, the form says what and keeps what you typed.

The logs are synthetic and cover **1 to 15 November 2026 (UTC)**. A ticket reported outside that period finds no logs and gets a report saying there is not enough data. For a meaningful result, use the reported time of a seeded incident.

## What to tell engineers about it

- **What it is:** a first-pass investigator. It reads the logs, finds the service that failed first, checks recent changes, searches known issues, postmortems and runbooks, and proposes a cause with evidence and fix steps.
- **What it is not:** it does not fix anything, it does not watch alerts (a person starts each run), and the demo runs on synthetic data only.
- **Safety:** each run is bounded (at most 5 model calls and 180 seconds), personal data is masked, the agents have read-only database access, and a person signs off whenever it is unsure.
- **Results so far:** on the 25 held-out test incidents it named the right cause in all 17 known, noisy and cascading cases, the right origin in all 25, and said UNKNOWN on all 4 unknown ones. A baseline with no model scored the same on these clean synthetic cases, so it still has to be tried on real incidents in a pilot. Details are in [EVALUATION.md](../EVALUATION.md).

## If something goes wrong

| What you see | What to do |
|---|---|
| The app's server is not answering | `docker compose up -d api ui`, then reload the page |
| Another copy of the app is using this database | two APIs were started; stop one, then reload the page |
| The database is not answering | `docker compose up -d db`; the API reconnects on its own |
| The analysis could not finish (interrupted by a restart) | the API restarted during the run; press Analyze again |
| No incidents in the list | load the dataset: `docker compose --profile seed run --rm seed` (this clears saved runs and reviews) |
| A report says there is not enough data | the reported time is outside the log period; see step 9 |

To look closer: `docker compose ps` shows what is running, and `docker compose logs api --tail 20` shows the API's latest log lines.
