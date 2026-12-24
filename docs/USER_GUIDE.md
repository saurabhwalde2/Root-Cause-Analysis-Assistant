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

A sign-in lasts 12 hours. **Sign out** is in the menu under your username in the sidebar. **Change password**, in the same menu, asks for your current password and signs you out everywhere else. If you forgot the password, ask whoever runs the app to reset it.

**Point to make:** everything runs on this one machine: a database, an API that runs the agents, and this web page. The only thing that leaves the machine is masked text sent to the Gemini model, and to Groq if it was switched on as a backup. If a Tavily key was added, cleaned error words are also sent to search the web.

## 1. Check the AI model

Open an incident that has no report yet (section 2). Under what users are seeing you will find one of these:

| Message | Meaning |
|---|---|
| AI model on: *N* AI requests left today ... The count resets on ... | Gemini is connected; this many requests are left today over all its models |
| AI model off: reports are still made, from the logs and known problems only. | no API key configured; reports still work, built without the model |
| Today's AI allowance is used up. | the same as model off until the quota resets |
| The database is not answering / The app's server is not answering | something is down; run the start command again |

**Point to make:** the model is optional. If it is unavailable, every agent has a rule-based path, so a run always ends with a report.

Your username is in the sidebar; press it to see your role. The username goes on your reviews, status changes and learned fixes.

## 1a. Members and leads

A **member** sees the incidents they added and the ones assigned to them, on every page. On those they can do everything in this guide: analyze, review, assign, say it is fixed. A **lead** sees and assigns all incidents and also:

- approves or rejects learned fixes, and withdraws a published one that turns out to be wrong.
- opens the **Team** page to make someone a lead or a member, or to switch off **Can sign in** when they leave. Change it in the table, then press **Save changes**. The last lead cannot be changed until there is another.

**To assign an incident,** open the **Dashboard**, tick the box at the start of its row in **List of incidents**, choose a person in **Assigned to** and press **Assign**. Choose *Nobody* to take it back. **Assign to me**, there and on the Incidents page, gives it to you. The person you choose then sees the incident. Whoever had it before no longer does, unless they added it or are a lead; that includes you.

When someone assigns you an incident, a notice appears in the sidebar on every page, within 30 seconds if the app is already open. Press the incident in it to open it; it then leaves the notice. **Only assigned to me**, above the list on the Incidents page, hides the rest of the list. It does not change the Dashboard.

**Point to make:** the check is made on the server, so a copied link to someone else's incident says it was not found.

## 2. Pick an incident

On the **Incidents** page, press **Investigate** at the end of a row, or the incident's title. The list is newest first, 15 to a page, and the search box finds a number or a title. Each line shows the title, ID, report time, severity, whether it is fixed and who has it; these are synthetic internal IT incidents (network, security, sign-in, laptops, email, files and printing; see [IT_DATASET.md](IT_DATASET.md)). Good ones to show:

- **INC-2004**: MFA prompts stop arriving, and VPN sign-in fails with them. The cause is a key rotated in the MFA service shortly before. It shows the assistant tracing a failure back to where it started and linking it to a change.
- **INC-2118**: a password attack locks many staff out of their accounts. It shows a security incident, where nothing is broken.
- **INC-2655**: the web proxy runs out of network ports, which no document describes. It shows the assistant answering UNKNOWN and asking for a person instead of guessing.
- **INC-2567**: shared drives and the VPN refuse logins, and the error codes point at a full connection pool. The real cause is an expired directory certificate, stated only in a log line with no error code. Matching codes alone gets this one wrong.

These numbers are for the 15-day demo data (62 incidents). Loading another size gives the same numbers to different problems.

The **Investigate** page then shows one incident; **All incidents** goes back to the list. The top of the page shows the ticket: ID, title, severity, when it was reported and the services named in it. Times are in India time unless `DISPLAY_TIMEZONE` sets another zone. Point at the **?** next to the report time for the seconds and the UTC time, which tickets often use. **What users are seeing** is the text of the ticket.

An incident that was analysed before opens with its latest saved report, and the button then says **Analyze again**. The page address names the incident, so you can share it. On the **Dashboard**, tick the box at the start of a row in **List of incidents** and press **Open incident**. The five numbers at the top (**Open**, **Critical open**, **Reports to check**, **Unassigned**, **Fixed**) are buttons: press one to see only those incidents, and again to see all. **Fixed** shows the solved incidents. With more than 500 incidents the list has pages, newest first; the filters search the page you are on, and **Unassigned** counts that page. The Incidents page searches only the newest 500.

## 2a. Say whether it is fixed

At the end of the page, after the report, is **Is it fixed?**: **Not fixed yet**, **Being worked on** or **Fixed** (stored as open, in progress and resolved). Only a person can say a problem is fixed: the assistant never applies fixes. The dashboard counts what is set here.

1. Press **Start work** when someone begins, or **Mark as fixed** once you have checked that everything works again. **Stop work** and **Reopen** take these back.
2. A short form opens. Add a note if you like. For **Mark as fixed**, answer *How did you confirm it's fixed?* The list holds the checks from the report's *How to confirm it's fixed*, if the incident was analysed. Otherwise choose *I checked it another way* and describe it in the note. A critical (SEV1) incident always needs a note.
3. Press the button in the form. The label changes at once, and the dashboard shows it the next time it loads (it refreshes itself every 10 seconds). **Cancel** changes nothing.

**Past updates** lists every change with who, when, how it was confirmed and the note. If someone else updated the incident after you opened the page, you are told so; reload and try again.

Once an incident is **Fixed**, **Save this as a known problem** appears under the box. It is filled in from the ticket, the report (if the incident was analysed on this page; a reviewer's correction replaces the report's cause and starting system, and **What caused it** is then left for you to write, as it is when the cause is unknown) and the note you saved with **Mark as fixed**; correct anything that is wrong and press **Save as a draft**. The draft waits on the **Learned fixes** page in the sidebar, where a lead presses **Approve** or **Reject**. An approved fix can still be rejected until it joins the knowledge base. Each group there shows 25 fixes at a time; choose another page under the list to reach older ones. Approved fixes join the knowledge base when whoever runs the system publishes them (`rca-kb-learn`), unless the incident was reopened since, in which case the fix waits until it is fixed again; after that the assistant can find the fix for similar incidents and cites it as a *Learned fix* `LRN-0001`. If a published fix turns out to be wrong, a lead presses **Withdraw** on it: the assistant stops suggesting it at once, and this cannot be undone. Older reports that cited it still open, with a warning not to follow it. If the fix is no longer listed because its ticket was deleted, ask whoever runs the system to withdraw it.

**Point to make:** this is the input, what an on-call engineer would write in a ticket. The assistant reads the logs from 30 minutes before to 10 minutes after the reported time, and further back (up to 6 hours) if errors were already under way.

## 2b. Add logs to an incident (optional)

If you have the error in front of you, give it to the assistant: when you create the incident, or later with **Add logs** on its page (continue at step 1). Saved logs can be removed: open the incident and, under the report, press **Logs added by hand**, **Remove**, then **Remove these lines**. Later analyses leave them out, and reports already made do not change. Use made-up logs only in the demo, because the text can go to the AI model.

Paste the lines or choose the file under **Add logs (optional)** in the **Create incident** form (section 9). After **Create incident**, the next page shows the lines already checked; continue at step 2. If you named no affected system, choose one and press **Check**. Nothing is saved until you press **Save and analyze**, so do that before you reload the page. **Replace** drops the lines so you can give others.
**Open incident** goes on without adding any, and **All incidents** goes back to the list. The lines are then not saved, but the list says so and offers **Check and save** or **Drop them** until you reload or close the page. It keeps them for the newest incident only.

1. Paste log lines or an error message, or choose a log file: `.csv`, `.tsv`, `.json`, `.jsonl`, `.ndjson`, `.log` or `.txt`, up to 2 MB and 10,000 lines. A longer file is refused, and rows that cannot be read count too.
   - For a CSV or JSON file, the page shows which column holds the message, the time and so on after you press **Check**. Change one if it is wrong, then press **Check** again.
   - For a screenshot, copy its text first: in the Windows 11 Snipping Tool, choose **Text actions**. Paste the text and compare codes and times with the picture.

   If the system is not in the list, choose **Not listed / other**, the last choice. Name the system in the ticket's title, because the report only says "Not listed / other".

   Choose the system for lines that do not name one, and the time zone for times without one.
2. Press **Check**. The table shows how each line was read: time, system, level, error code and text, with private details hidden. A stack trace stays with the line above it. Nothing is saved yet.
3. Press **Save and analyze**. The lines count for this incident only, together with the logs already in the system.

If a line has no time, the time the incident was reported is used and the report goes to a person to check. An analysis reads every line you add to its incident, whatever its time. If lines are not from around the time of the report, the page says so and the report goes to a person to check; if the times look wrong, change the time zone. If an analysis of this incident was already running when you saved, it does not read the new lines: press **Analyze again** when it ends.

Copy lines from one place only: a line that is already in the system's logs is counted twice.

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
- **How sure the assistant is** (the confidence): *Low*, *Medium* or *High*, with the reason or what it means underneath. *Low* is a score under 0.6 (the default of `REVIEW_CONFIDENCE`), and a person must check the report. *High* is 0.9 or more. It is the assistant's own estimate and not a measured chance of being right: a *High* answer can still be wrong. *Low* gives the reason for this report, for example *Because no known problem matched*;
- a yellow box, *A person needs to check this report before anyone acts on it*, if that is so, with the reasons in plain words (for example *the assistant is not sure enough of its answer*, *the cause is not known*, *this is a critical (SEV1) incident*, *the AI's answer was not fact-checked*, or *the report says it started in X, but the logs point to Y*). **Review report** opens the tab for it;
- other notes, if any: one saying why the AI model was not used (no logs, no AI requests left, or no answer) and where the cause came from; or *A backup AI model wrote part of this report*.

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

### Suggested from the web

When the cause is unknown, or no known problem matches, the assistant searches the web by itself and shows a possible solution under its own steps. It needs a Tavily key in `.env`.

- It is **not confirmed**. It comes from web pages, and it does not change the report, its confidence or the review.
- Each step has a risk, how to check it, and the number of the page it came from. **Searched for** shows the exact words that were sent.
- **Accept: worth trying** records your decision. It runs nothing and does not close the incident. **Reject** folds the suggestion away. You can give a reason, and change the decision later.
- If an accepted suggestion solved the problem, tick **The web solution fixed it** in the **Mark as fixed** form. Its cause, steps and web pages are then saved as a draft, and a lead approves or rejects it on **Learned fixes**.
- If you leave the box empty, the suggestion still fills the empty fields of the learned-fix form. Correct it to what really worked.
- If nothing useful was found, find an exact error line, a request ID or the action that failed, press **Add logs**, and analyze again. A ticket that only says "Something went wrong" rarely gets more than general checks.

### Add or update a knowledge-base document

**Knowledge base** in the sidebar lists the documents the assistant searches. Find one by title, ID, system or error code, and switch on **Show** to read it.

1. Press **Add document**, or **Update** under an open document. You can fill in the form from a `.md` or `.txt` file; the page says what it could not use.
2. Put each fix step on its own line. A step can say `Where:`, `How:` and `Check:`. Leave **Type of problem** empty if none fits; the report then says the cause is not known, but still shows the document's steps.
3. Press **Save as a draft**. A lead approves it on **Learned fixes**, where the version in use can be shown next to it.
4. Whoever runs the system publishes it with `rca-kb-learn`. New analyses can find it from then on.

An update becomes a new document (`LRN-0002`) and the old one is no longer searched. Reports that used the old one still open and name the newer version. If you withdraw the new version, the old one does not come back. Documents without fix steps, such as handbooks, cannot be updated here. Word and PDF files are not accepted.

## 6. Tab: How it worked this out

A line with one point per agent step, in the order they ran, named for what it did (*Read the logs*, *Found where it failed first*, *Checked the report against the evidence* and so on). Each says what it **Checked** and what it **Found**, with its time and model calls:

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

1. If the run is waiting, read the reasons in the yellow box above the tabs.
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

On the **Incidents** page, press **Create incident** at the top and fill in **Incident number** (for example `INC-5001`, or just `5001`), **Short title**, **What are users seeing?**, **Severity**, **Date reported**, **Time reported (IST)** and **Affected systems**, add logs if you have them, then press **Create incident**. The new incident opens; analyse it the same way. If something is missing, the form says what and keeps what you typed.

The logs are synthetic and cover **1 to 15 November 2026 (UTC)**. A ticket reported outside that period finds no logs and gets a report saying there is not enough data. For a meaningful result, use the reported time of a seeded incident.

## What to tell engineers about it

- **What it is:** a first-pass investigator. It reads the logs, finds the service that failed first, checks recent changes, searches known issues, postmortems and runbooks, and proposes a cause with evidence and fix steps.
- **What it is not:** it does not fix anything, it does not watch alerts (a person starts each run), and the demo runs on synthetic data only.
- **Safety:** each run is bounded (at most 5 model calls, 6 with a web search, and 180 seconds), personal data is masked, the agents have read-only database access, and a person signs off whenever it is unsure.
- **Results so far:** on the 25 held-out test incidents it named the right cause in all 17 known, noisy and cascading cases, the right origin in all 25, and said UNKNOWN on all 4 unknown ones. A baseline with no model scored the same on these clean synthetic cases, so it still has to be tried on real incidents in a pilot. Details are in [EVALUATION.md](../EVALUATION.md).

## If something goes wrong

| What you see | What to do |
|---|---|
| The app's server is not answering | `docker compose up -d api ui`, then reload the page |
| Another copy of the app is using this database | two APIs were started; stop one, then reload the page |
| The database is not answering | `docker compose up -d db`; the API reconnects on its own |
| The analysis could not finish (interrupted by a restart) | the API was stopped during the run, or crashed twice (after one crash the analysis goes on by itself); press Analyze again |
| No incidents in the list | load the dataset: `docker compose --profile seed run --rm seed` (this clears saved runs and reviews) |
| A report says there is not enough data | the reported time is outside the log period; see step 9 |

To look closer: `docker compose ps` shows what is running, and `docker compose logs api --tail 20` shows the API's latest log lines.
