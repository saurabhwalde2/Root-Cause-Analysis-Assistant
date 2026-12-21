# Edge-case audit

30 November 2026. The running system was put through what a real on-call week throws at it: bad and odd input, tickets that don't match the logs, many requests at once, reviews in every state, the database going away, the API restarting mid-run, and a model that refuses every call. Nine bugs were found and fixed. Everything below passes on the final code.

The model was switched off for these checks (an API started with `GEMINI_API_KEY=replace-me`), so the audit spent no quota. The "bad key" case sent two requests that Google rejected.

## How to repeat it

```powershell
$env:GEMINI_API_KEY = "replace-me"; uv run uvicorn rca.api.main:app --port 8001
uv run python scripts/edge_case_audit.py --api http://127.0.0.1:8001
```

The script refuses an API whose model is on, unless you pass `--allow-llm`. It creates custom incidents with IDs `INC-9xxxxx`, which then show in the incident picker; a re-seed removes them. The infrastructure cases in the second table were run by hand, as described there.

## Results

### Scripted checks: 71 of 71 passed on the last run

Since 2026-12-17 the script has 72 checks: a ticket a year ahead is now refused with 422 instead of analysed, and a year-1 date was added. The table shows the new counts; the script has not been re-run since.

| Group | Checks | What was tried |
|---|---|---|
| Input | 34 | malformed incident IDs (lower case, too short or long, SQL, empty), every field too short or long, unknown severity and services, 11 services, a non-date, a date a year ahead, a date in year 1, an unknown field, a number as title, each required field missing, broken JSON, a `text/plain` body, a 70 KB body, a NUL character, a lone UTF-16 surrogate, Hindi, Hebrew and emoji, HTML and Markdown in a title, an email, card and phone number in the symptom, a time with no offset against one with `+05:30` |
| Lookup | 12 | unknown and malformed incident and run IDs, SQL in a run ID, a review of a run that doesn't exist, the wrong HTTP method, an unknown path, the quota endpoint with the model off |
| Incident | 8 | a ticket from 2020 (no logs), a ticket at the quietest hour of the dataset, a user-written ticket at INC-2058's time naming no service, the same with "ignore all previous instructions" in the text, the same naming the wrong services |
| Lifecycle | 15 | a review while the run is still going, six analyses of one incident at once, a correction with nothing corrected, an unknown category, a 2001-character comment, approve, a second review of a finished run, two reviews of one paused run at the same moment, evidence without the hidden dataset tag |
| Load | 3 | 12 analyses started at once, 100 parallel incident lists |

What the answers looked like:
- **No evidence:** a ticket with no logs, or at a quiet hour, gets UNKNOWN with no origin, confidence 0.2, and goes to review.
- **The user-written copy of INC-2058** finds the same cause and origin as the seeded ticket. So does the copy carrying an injection, and so does the copy naming the wrong services.
- **Shared answers:** six simultaneous runs of one incident give the same answer.
- **PII** in a ticket is masked before it is stored. Non-ASCII text is stored unchanged. HTML and Markdown in a title show as literal text in the UI (checked in a browser: no image, link or bold is rendered).
- **Time zones:** a time with no offset is taken as UTC.

### Infrastructure checks, run by hand

| Case | How | Result |
|---|---|---|
| Database stops | `docker compose stop db` with the API up | every endpoint answers `503 database unavailable` within the 5 s wait; nothing hangs; the UI says "Database unavailable" within one wait |
| Database comes back | `docker compose start db` | `/health` is 200 again within seconds, with no API restart |
| Database restarts under a running API | restart `db`, then analyse straight away | **was a bug**, fixed: the first runs failed on dead pooled connections; now all four runs started right after the restart complete |
| API restarts mid-run | a `running` run whose process is gone, then an API restart | **was a bug**, fixed: the run stayed `running` for good; it is now closed as `failed: interrupted by restart` when it is next read |
| API restarts while a run waits for review | pause a run, restart the API, approve it | the run is still waiting after the restart and completes when approved |
| No usable model | API started with an invalid key, INC-2702 analysed | deterministic report in 1.1 s, BAD_CONFIG_DEPLOY, confidence 0.4, review required for the right reasons |
| API not reachable | the UI's API stopped | the UI says "API not reachable at …" instead of a stack trace |

## Bugs found and fixed

1. **Run totals left out failed calls.** A call that failed after reaching the model counted against the run budget but not in the run's `llm_calls`. The run total is now the sum of its steps' logical calls, as the budget counts them. On the bad-key run it shows 2 instead of 0. Test: `test_run_totals_count_a_failed_call_the_way_the_budget_does`.
2. **A NUL character in a ticket or review comment gave HTTP 500.** PostgreSQL cannot store NUL in text, and text pasted from a terminal can contain one. The API now drops NUL characters from free text.
3. **A quiet window blamed a healthy service.** At an hour with no failures, the report said order-service "fails first in 100% of failing requests". The line behind it was a harmless "succeeded on retry" warning. Now, when no request failed, only a coded error that isn't background noise can name an origin, and the report says "no request failed and no error code was logged in the window". Tests: four in `test_correlation.py`. The 40 labelled incidents and the dev baseline give the same answers as before.
4. **A correction could say nothing.** `{"decision": "corrected"}` with no category or origin was accepted and closed the run. A correction must now name the right category or origin, and an approval or rejection may not carry either.
5. **Reports on the external provider cited no log line.** The provider logs nothing itself, so the deterministic report's evidence panel was empty. It now cites the lines that blame the provider (PAY-5041 at payment-service).
6. **A run cut off by a restart stayed `running` for ever.** The startup sweep only closes runs already past the 180 s deadline, so a run interrupted 30 s in was never closed. A run still `running` more than `RUN_DEADLINE_S + RUN_ORPHAN_GRACE_S` (180 + 60 s) after it started is now closed as failed when it is read. Test: `test_a_run_cut_off_by_a_restart_is_closed_when_it_is_read`.
7. **The first runs after a database restart failed.** The pools handed out connections that had died with the database. Every pool now checks a connection before handing it out.
8. **The UI gave the wrong advice when the database was down.** It said "No incidents loaded. Run the seed job first", after waiting about 15 s. It now says the database is unavailable after one wait.
9. **Smaller UI and report fixes:**
   - Dates now include the year, so a 2020 ticket no longer reads as this year.
   - The page no longer fetches the incident list twice, which could crash if the API dropped between the two calls.
   - Fix steps split from a document's Resolution text no longer keep a trailing semicolon, and each starts with a capital letter.
   - An oversized upload (64 KB to 1 MB) now gets its 413 answer instead of an occasional connection reset.

TC-04 (red-herring deploys) was also checked incident by incident, with no model, on all 40 incidents:
- No incident was answered BAD_CONFIG_DEPLOY wrongly.
- Every change on the failing service was rated high relevance.
- The three unrelated gateway deploys in ambiguous incidents (INC-2864, INC-2324, INC-2672) were rated low.
- The noisy incidents' red-herring deploys sit on services outside the failure, and the analyser rightly ignored them.

## Still open

- **Test incidents clutter the picker.** The audit, the integration tests and the UI's custom-incident form all write into the shared database: the audit's 55 `INC-9xxxxx` tickets were removed by hand afterwards (with their 97 runs; the 15 requests that reached the model were kept so the quota count stays right), and 12 from tests remain. The page opens on the oldest incident, so a custom ticket with an old date would come first. Nothing in the API can delete or hide a custom incident; a re-seed clears them.
- **Two reviews of one paused run at the same moment** both succeed and both are stored, so a double click on Submit records the decision twice. Harmless when both say the same; two different decisions at the same moment would both be kept, with nothing marking which came last.
- **The quota counter counts requests the provider rejected.** With a bad key, each rejected call lowers "requests left today", though Google doesn't count it. It errs on the safe side.
- **The report can show no log line.** When the model cites only knowledge-base chunks, the evidence panel lists no log lines, although correlation found them. This belongs to the UI rework.
- **The UI reports quota with the model off.** It still shows "LLM requests left today" when the model is switched off.
- **Live-model edge cases** (an injection read by the real model, a provider outage halfway through a run) are covered by unit tests with fakes and by the earlier live runs. They were not repeated here, because they need quota.
