# Progress log

Single place to see where the project stands. Newest entries on top.

## Status

Updated 24 December 2026. The POC is finished and works on synthetic data. Work since then has made it safer and easier to use; it is not ready for paying customers yet.

| Area | State |
|---|---|
| Demo | 15 days of internal IT data: 62 incidents, 935,656 log lines, 61 documents |
| Accuracy, held-out test split (shop data, second run 2026-12-01) | right cause 17/17, right origin 25/25, unknown causes left as UNKNOWN 4/4 |
| Accuracy, IT data (52 incidents, 2026-12-24) | right cause 43/44 with the model, 37/44 without; origin 52/52; unknown causes 8/8 |
| Real incidents | not measured; needs a sample export |
| Launch review | first batch (screens) and second batch (clean-up) done, and login with member and lead roles; customer log connections, hosting, paid Gemini plan, backups and legal basics need decisions |
| AI models | Gemini, with Groq switched on in the demo as the last one asked; Tavily web search is on in the demo for unknown causes |
| Code | the work of 24 December is not committed; `915edb3` (23 December) is committed on `launch-readiness` but not pushed; `main` has neither |

### Latest: regression check (24 December 2026)
One command now says whether a change made the assistant worse: `uv run python -m rca.eval.regression`. It runs 29 fixed cases, compares them with the last accepted run and ends with passed, failed or incomplete. Without the model it takes about 15 seconds and passes today. After a prompt or model change use `--mode live`. The first live run passed: 18 of 19 causes and every origin right, nothing made up. It is saved as the live baseline that later runs are compared with.

### Waiting on you
1. Decide on the third batch of the launch review.
2. Decide on committing and pushing the work since `915edb3`, then merge `launch-readiness` into `main`. GitHub last checked the branch on 2026-12-21.
3. Confirm the RPM and RPD limits in AI Studio, and that the project has no billing account.
4. Rehearse the demo twice (`docs/demo_script.md`) and record a backup.
5. For a trial on real data: a sample export, past incidents with confirmed causes, and permission to hold the data (TASK.md, Next steps).
6. Solutions suggested from the web are in the demo but switched off ([spec](superpowers/specs/2026-12-24-web-solutions-design.md)): create a Tavily account, put `TAVILY_API_KEY` in `.env` and restart the API.
7. Approve step 2 of the AI audit plan (TASK.md), which changes prompts.

## Project docs

The main ones are at the repo root. `docs/` holds the guides and this log, and `docs/history/` the original spec, its review and older audits.

| Doc | Status | Covers your ask for |
|-----|--------|------|
| [ARCHITECTURE.md](../ARCHITECTURE.md) | final | **architecture** |
| [DESIGN.md](../DESIGN.md) | final | detailed design |
| [REQUIREMENTS.md](../REQUIREMENTS.md) | final | requirements |
| [RULES.md](../RULES.md) · [AGENTS.md](../AGENTS.md) · [CLAUDE.md](../CLAUDE.md) | final | rules for anyone changing the code |
| [DATA_DICTIONARY.md](../DATA_DICTIONARY.md) | final, with an example line per error code | data |
| [TASK.md](../TASK.md) | live | task board + decisions log |
| [TEST_PLAN.md](../TEST_PLAN.md) | live | **testing** |
| [EVALUATION.md](../EVALUATION.md) | live: test runs, baseline, error analysis, IT results, regression check | evaluation |
| [ANALYTICS.md](../ANALYTICS.md) | metrics defined; figures from the test and dev runs | **analytics** |
| [SECURITY.md](../SECURITY.md) | live; pre-demo checklist ticked | security |
| [README.md](../README.md) | final | front door |
| docs/PROGRESS.md | live | **progress** |
| [architecture.html](architecture.html) | 2026-12-24 | flow and architecture diagrams |
| [USER_GUIDE.md](USER_GUIDE.md) | 2026-12-24 | how to use the app, step by step |
| [demo_script.md](demo_script.md) · [manager_summary.md](manager_summary.md) | final | the demo and the one-page summary |

## Change log

### 2026-12-24: Project docs brought up to date
- The docs were compared with the code, and outdated lines, a dead link and missing entries are corrected. The list is in TASK.md.
- The no-model step of the demo script now switches off both AI providers.

### 2026-12-24: A backup AI provider, and analyses that survive a crash
- When both Gemini models cannot answer, Groq can. It is on in the demo and off by default. A report it worked on always goes to a person, and the report says why the model changed.
- On five test incidents Groq gave the right cause in four and answered UNKNOWN, as expected, in the fifth.
- After a crash, an analysis goes on from its last finished step when the app starts again. Before, it was marked failed.

### 2026-12-24: Logs from the engineer
- Someone creating an incident can paste log lines or give a CSV, JSON or text file. The page shows how each line was read before anything is saved, with private details hidden.
- The lines count for that incident only and can be removed again.

### 2026-12-24: New Incidents page and a new design
- The app opens on **Incidents**: create one, search the list, press **Investigate**.
- The Dashboard starts with five numbers that filter its list. Incidents are assigned there, by members too for those they see.
- Every screen was reviewed for wording, colour and small windows.

### 2026-12-24: Evaluation of all 52 IT incidents
- Right cause in 43 of 44, right origin in all 52, all 8 unknown causes left as UNKNOWN. No wrong answer finished without a review.
- A drop in search quality on the shop data, from 17 December, was found and fixed.
- A report holds up to 10 fix steps (was 6), and the daily stop is back at 90 % of the Gemini limit.

### 2026-12-23: Audit fixes
- Most findings of the second audit are fixed. Still open: backups on another disk, alerts, and a fix for the `orjson` package.
- People can change their own password, a lead can withdraw a learned fix that is wrong, and changes to roles and access are recorded.
- One person can start 20 analyses a day. Confidence shows as Low, Medium or High in place of a percentage.

### 2026-12-21: New assignments and a filter
- People are told in the sidebar when an incident is assigned to them, until they open it.
- The incident list can show only what is assigned to you. The demo has it. Details in TASK.md.

### 2026-12-21: Accounts and sign-in
- Everyone registers and signs in. Members see their own and assigned incidents; leads see all of them and assign them.
- Leads have a Team page to change roles and switch accounts off.
- Reviews and status changes carry the account that made them, where they used to carry a typed name.
- The demo has it. Details in TASK.md.

### 2026-12-21: Large incident lists and a clean-up
- With more than 500 incidents, the dashboard list has pages, newest first, and links to old incidents work.
- A page number that is far too big gets a clear "invalid" answer instead of a server error.
- Two missing database indexes are added (migration 0009).
- An old script that no longer ran is deleted, and the colour theme is kept in one file.

### 2026-12-21: Lighter incident pages and a package scan
- Opening an incident no longer loads the whole dashboard.
- GitHub now scans the installed packages for known vulnerabilities. Details in TASK.md.

### 2026-12-21: Small fixes from the pre-launch review
- Step ratings stay with their own report. If two people review the same report, the page tells the second one to reload before saving.
- The page shows the review limit the API uses, and `DISPLAY_TIMEZONE` sets the time zone.
- Everything since `f346ac3` is committed on the branch `launch-readiness`. Details in TASK.md.

### 2026-12-21: Two clearer cause names
- "A key or secret does not match" and "No free network addresses or ports left" replace two names that fitted only some of their cases.

### 2026-12-21: Launch review, second batch: clean-up
- The demo script and user guide named incidents that are not in the demo, or that now stand for other problems. Both use real ones, checked against the saved reports.
- Seven outdated or duplicate files are deleted. The interview guide, project explainer and prompt kit moved to `Desktop\rca_personal_notes`.
- The original spec, old audits and entries before 19 December are in `docs/history/`.

### 2026-12-21: Launch review, first batch of screen fixes
- Choosing an incident opens its latest saved report. Links to an incident work, and dashboard rows open it.
- The new-incident form says what is wrong, keeps what was typed, and uses India time like every other screen.
- The ticket text is shown. Masked values read "[hidden IP address 56e7f8]".
- A real menu, a logo, one way of writing severities, and no labels cut off. Practice wording is gone.

### 2026-12-21: The app checks its database version
- The API refuses to start when the database is missing a schema change, and says to run `rca-migrate`.
- Migration 0008 lets the API's role read the version table. The demo has it.

### 2026-12-21: Safer restarts, container limits and screen tests
- Stopping the app now lets a running analysis finish (up to 30 seconds) instead of dropping it.
- Only one API process can use a database, so an incident cannot be analysed or reviewed twice at once.
- Containers have memory and log size limits, and the API and web page run with fewer rights.
- The evidence, review and dashboard screens have tests. The demo runs this version.

### 2026-12-21: Unsafe settings are refused, and a loop crash is gone
- The app no longer starts with settings that would break it or switch off review of unsure reports, or with the example passwords. The error names the setting.
- Two services that call each other and fail together no longer crash an analysis. The demo has no such services.
- The GitHub checks now use their own passwords. The demo was rebuilt and uses both fixes.

### 2026-12-21: Loud errors are no longer dropped
- With more than 15 kinds of errors in a window, only the earliest were kept, without a warning, and the wrong service could be blamed. Now the earliest and the loudest are kept, and a person checks the report.
- No demo incident has that many, so their results are the same. The demo was rebuilt and uses the fix.

### 2026-12-21: More kinds of secrets are masked
- Secrets such as `DB_PASSWORD=...`, `Authorization: Basic ...`, cookies and signed links were stored and sent as they were. They are now masked, on import and before every model call.
- None of the messages in the demo database changes. The demo was rebuilt and uses the new rules.
- Still open: names, employee IDs and passwords written in a sentence. Details in TASK.md.

### 2026-12-21: A command that deletes old data
- `rca-purge` lists old checkpoints, unreviewed runs, saved model answers and imported data. It deletes them only with `--apply`.
- Nothing was deleted from the demo. Its list is empty, because its runs are two days old. A database backup was restored once as a test, and it matched.
- Login is still open. Details in TASK.md.

### 2026-12-20: Nine more audit fixes
- A run whose result cannot be saved is tried again and logged. If Google retires the default model, the fallback answers.
- The incident picker shows the newest incidents first. Long text no longer slows masking down.
- Changing the embedding model or chunk size reloads the knowledge base. An incident can have only one open draft, and the same change number from two systems is kept twice.
- The same checks as before a commit now also run on GitHub after a push. Login and deleting old data were left for a decision. Details in TASK.md.

### 2026-12-20: Five audit fixes
- A Gemini key set in the shell can no longer turn the model on for the real-data copy.
- A review that was saved while the database failed no longer leaves the run stuck, and a later decision is kept.
- A fact check that does not support the report but names no claim now asks for review. Outages across more than 10 services can be analysed. A re-seed no longer lets a new learned fix replace an old one. Details in TASK.md.

### 2026-12-19: Ready for a trial with real exports
- An analysis no longer fails when a longer look-back is too slow: it uses the last window it could read and asks for review.
- The import report shows how usable the logs are before anything is stored.
- The data rule now allows masked real data in the separate copy, with Gemini off. No real export has been tried. Details in TASK.md.

### 2026-12-19: Service catalog and import of exported data
- Services and error codes now come from a file, so the app can describe another system without code changes.
- `rca-import` loads exported logs, changes, incidents and runbooks into a separate copy of the app, masked, with a trial run first.
- 1,086 tests pass and the no-model results are unchanged. Tried with made-up exports only. Details in TASK.md.

### 2026-12-19: Checks before every commit
- Git now runs Ruff and every test before a commit and stops it if one fails (about 100 seconds).
- Tried with good and bad commits in a separate repository. No commit was made in the project. Details in TASK.md.

### 2026-12-19: Stronger filter and masking, protected history
- The instruction filter catches split, disguised and some foreign-language phrases; masking covers more kinds of private values, including separate log fields.
- The app can no longer change saved reviews or call records, and a data reload keeps today's Gemini count.
- 1,000 tests pass; no-model evaluation results are unchanged. Details in TASK.md.

### 2026-12-19: Lower limits and Gemini controls
- Lower limits on requests, queued analyses, tokens and daily Gemini use.
- A setting turns Gemini off, and a model that fails five times in a row is left alone for five minutes.
- The API log now warns about refused requests, a full queue, daily quota use and pauses.
- 944 tests pass; no-model evaluation results are unchanged. Details in TASK.md.

### 2026-12-19: A test database and four fixes
- Tests run in their own database, `rca_test`, and never touch the demo data.
- A person now reviews a report if its fact check did not run, or if it names a different starting service from the logs.
- Change records in an unfamiliar format are shown as plain text, and prompts include dates when the logs cross midnight.
- 932 tests pass; no-model evaluation results are unchanged. Two live runs with the model (INC-2513, INC-2004) were right; a full evaluation with the model was not run. Details in TASK.md.

### 2026-12-19: Late-reported faults and 15 days of data
- Log analysis looks back, up to 6 hours, when errors are already under way at the window's start, and asks for review if they go back further.
- `rca-gen --scale large` writes 15 days of logs with the medium incidents spread out. Loaded into the database on 2026-12-19, after a verified backup.
- Full evaluation on that data, and ten new problem types with eight solutions, loaded into the live database: EVALUATION.md, 2026-12-19.
- Details, checks and what is pending: TASK.md, 2026-12-19.

Older entries: [history/PROGRESS_2026-11-28_to_2026-12-17.md](history/PROGRESS_2026-11-28_to_2026-12-17.md).
