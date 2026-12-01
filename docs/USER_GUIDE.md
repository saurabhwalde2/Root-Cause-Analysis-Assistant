# User guide

How to use the RCA Assistant, step by step, written so you can walk an engineer through it. Each step says what to do, what you will see, and the point to make. Setting the system up is covered in the [README](../README.md#7-set-up); the 10-minute demo running order is in [demo_script.md](demo_script.md).

## 0. Start the system

In PowerShell, from the project folder:

```powershell
docker compose up -d db api ui
Invoke-RestMethod http://127.0.0.1:8000/health
```

You want `status: ok`, `db: True` and `llm: True`. Then open http://127.0.0.1:8501.

**Point to make:** everything runs on this one machine: a database, an API that runs the agents, and this web page. The only thing that leaves the machine is masked text sent to the Gemini model.

## 1. Check the status in the sidebar

At the top of the sidebar you will see one of these:

| Message | Meaning |
|---|---|
| Model on. *N* requests left today; resets ... | Gemini is connected; this much of today's quota is left |
| Model off: reports are built from the evidence alone. | no API key configured; reports still work, built without the model |
| Daily model quota used up | the same as model off until the quota resets |
| Database unavailable / The API ... is not answering | something is down; run the start command again |

**Point to make:** the model is optional. If it is unavailable, every agent has a rule-based path, so a run always ends with a report.

## 2. Pick an incident

Choose a ticket in the **Incident** list in the sidebar. Each line shows the ID, severity and title; these are the 40 synthetic incidents. Two good ones to show:

- **INC-2058**: an external payment provider times out and the failure spreads up to checkout. It shows the assistant blaming the real origin, not the gateway that reported the error.
- **INC-2736**: a fault no document describes. It shows the assistant answering UNKNOWN and asking for review instead of guessing.

The top of the page shows the ticket: ID, title, severity, when it was reported (in India time) and the services named in it.

**Point to make:** this is the input, what an on-call engineer would write in a ticket. The assistant reads the logs from 30 minutes before to 10 minutes after the reported time.

## 3. Press Analyze incident

A progress box, **Analysing the logs...**, lists each agent as it finishes, for example:

```
Ticket intake done in 0.0 s
Log analyst done in 2.1 s
Correlation analyst done in 0.3 s
Knowledge search done in 0.4 s
Report writer done in 3.8 s
Fact checker done in 1.2 s
```

**Cascade analyst**, **Change analyst** and **Second search** appear only when their trigger fires. A run usually takes 5 to 40 seconds, mostly waiting on the model's rate limit. It ends with one of:

- **Analysis finished**;
- **Analysis finished: waiting for your review**: a person must check it before anyone acts on it;
- **Analysis failed**, with the reason.

**Point to make:** nobody steers it. A fixed workflow runs each agent in turn. Agents do not talk to each other; each reads and writes one shared case file. The model writes the explanation; finding the failing service and searching the knowledge base are plain code.

## 4. Read the verdict

At the top of the result:

- **Most likely cause** in plain words (for example "An outside provider is too slow") and a short summary;
- **Started in**: the origin service;
- **Confidence**, with a bar. Below 60 % a person must review;
- warnings, if any: *Needs your review before anyone acts on it. Why: ...* (low confidence, unknown cause, SEV1, a change on another failing service shortly before, and so on), *Built without the model*, or *The backup model answered at least one step*.

**Point to make:** the confidence is not just the model's opinion. It is capped when no document matches, when the error code is in no document, or when the failure pattern is unclear.

## 5. Tab: What to do

- **Fix steps**, in order. Each has **Where** (the service or setting), **How** (the concrete change), **Check** (how to tell it worked), a risk level, and the document it came from, for example *Known issue KI-008 "Payment provider slow responses cause checkout timeouts", Resolution section*.
- **How to tell it worked**: checks after the fix.
- **Who owns it**: the team that owns the origin service.
- **Why this cause**: the reasoning, one sentence at a time, each followed by its sources in plain words.
- **Also considered**: other possible causes, if any.

**Point to make:** these are suggestions only; the assistant never runs anything. Each fix step names the runbook or known issue it came from, so you can open the source.

## 6. Tab: How it was found

One panel per agent, in the order they ran. Each says what it **Checked** and what it **Found**, with its time and model calls:

- **Ticket intake**: the log window it chose;
- **Log analyst**: error groups per service, services that became slow, notes from the model, and how many lines were hidden from the model because they looked like instructions;
- **Correlation analyst**: the first failure in each service, as a timeline;
- **Cascade analyst** or **Change analyst**: only if they ran;
- **Knowledge search** (and **Second search**): the documents found, and whether they were close enough to name a cause;
- **Report writer** and **Fact checker**: what was written, and any citation that was never retrieved or claim that was not supported;
- **Human review**, if the run paused: the reviewer's decision.

**Point to make:** this is the audit trail. You can see exactly how it reached the answer and which steps used the model.

## 7. Tab: Evidence

- **Log lines**: the cited lines, always including where each service first failed, with time, service, level, error code and message;
- **Documents**: the knowledge-base passages, with type, title and section;
- **Changes**: deploys or configuration changes shortly before the first error;
- **Everything the knowledge search returned**: the exact search text and every hit.

Personal data shows as placeholders such as `<EMAIL_3fa2c1>`; it was replaced before it was stored.

**Point to make:** every claim in the report points at something on this tab, and the fact checker removes any citation the run did not actually retrieve.

## 8. Tab: Review

1. If the run is waiting, read *This report waits for a decision because:*.
2. Choose a decision:
   - **Approve**: the cause and the fix are right;
   - **Correct**: choose the right cause and/or starting service. You must change at least one, or the form refuses it;
   - **Reject**: the report is not useful.
3. Add a comment if you like, then press **Approve report**, **Save correction** or **Reject report**.

A paused run then completes. Earlier decisions are listed with who made them and when.

**Point to make:** the human decision is stored with the run, which is how we measure where the assistant is right and where it is wrong.

## 9. Add your own incident (optional)

In the sidebar, open **Add an incident** and fill in **Incident ID** (for example `INC-5001`), **Title**, **What are users seeing?**, **Severity**, **Reported at (UTC)** and **Affected services**, then press **Add incident**. It appears in the incident list; analyse it the same way.

The logs are synthetic and cover **1 to 3 November 2026 (UTC)**. A ticket reported outside that period finds no logs and gets a report saying there is not enough data. For a meaningful result, use the reported time of a seeded incident.

## What to tell engineers about it

- **What it is:** a first-pass investigator. It reads the logs, finds the service that failed first, checks recent changes, searches known issues, postmortems and runbooks, and proposes a cause with evidence and fix steps.
- **What it is not:** it does not fix anything, it does not watch alerts (a person starts each run), and it runs on synthetic data only.
- **Safety:** each run is bounded (at most 5 model calls and 180 seconds), personal data is masked, the agents have read-only database access, and a person signs off whenever it is unsure.
- **Results so far:** on the 25 held-out test incidents it named the right cause in all 17 known, noisy and cascading cases, the right origin in all 25, and said UNKNOWN on all 4 unknown ones. A baseline with no model scored the same on these clean synthetic cases, so the real test is real incidents in a pilot. Details are in [EVALUATION.md](../EVALUATION.md).

## If something goes wrong

| What you see | What to do |
|---|---|
| The API is not answering | `docker compose up -d api ui`, then reload the page |
| Database unavailable | `docker compose up -d db`; the API reconnects on its own |
| Analysis failed (interrupted by restart) | the API restarted during the run; press Analyze again |
| No incidents in the list | load the dataset: `docker compose --profile seed run --rm seed` (this clears saved runs and reviews) |
| A report says there is not enough data | the reported time is outside the log period; see step 9 |

To look closer: `docker compose ps` shows what is running, and `docker compose logs api --tail 20` shows the API's latest log lines.
