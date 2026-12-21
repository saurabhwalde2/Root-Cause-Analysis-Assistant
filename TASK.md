# TASK.md

Current phase: **POC done, launch review in progress** · Last updated: 2026-12-21

Phases D1 to D4 are finished; their checklists are in [docs/history/TASK_2026-11-28_to_2026-12-17.md](docs/history/TASK_2026-11-28_to_2026-12-17.md).

Still open from them:

- [ ] D1.1 **Owner:** record RPM and RPD for the two models and confirm no billing account is linked.
- [ ] **Owner:** rehearse the demo twice and make a backup screen recording.
- [ ] Time a cold start from `docker compose down -v` (target: under 10 minutes). It clears the demo's saved runs and reviews, so it needs approval.

## Decisions log

Decisions from before 19 December 2026 are in [docs/history/TASK_2026-11-28_to_2026-12-17.md](docs/history/TASK_2026-11-28_to_2026-12-17.md) and still apply unless an entry here changes them. An `R` number is a finding in [docs/history/REVIEW.md](docs/history/REVIEW.md).

- 2026-12-21: Small fixes from the pre-launch review (items 5, 6, 10, 11, 13 and 14, approved by the owner):
  - **Step ratings (5):** ratings and notes left after a failed save were sent with the next report opened. The form fields are now tied to their run.
  - **Two reviewers (10):** the review request takes an optional `reviews_seen`; if others reviewed the report since, the API answers 409 and stores nothing.
  - **Review limit (11):** `GET /runs/{id}` returns `review_threshold`, and the page uses it instead of its own 60 %.
  - **Learned fixes (13):** the page no longer shows a command to run. It is in the README.
  - **Screens (14):** new setting `DISPLAY_TIMEZONE` (default `Asia/Kolkata`), the report time also in UTC, darker captions, and the incident title in its intended font. `GET /quota` also returns `resets_at`.
  - **Git (6):** everything since `f346ac3` is committed on the branch `launch-readiness`. Not pushed yet, so the GitHub checks have not run.
  - **Checks:** the full host suite passes (it runs before every commit); Docker 1,287 passed, 9 skipped; Ruff clean. Looked at in a browser on `rca_test` with the model off; that run was removed. No Gemini requests.
  - **Not done:** a typed name is still lost on reload, and people can approve their own fixes; both need the login. The ticket's own text keeps its UTC times.
  - **Rollback:** `git revert` the commit "Fix small findings of the pre-launch review". No schema or data change.
  - **Demo:** not rebuilt; it still runs the earlier version until `docker compose up -d --build api ui`.

- 2026-12-19: Added `docs/history/IMPROVEMENT_PLAN.html`: bugs, risks, AI improvements, usage limits, new design, impact of each change and order of work. Documentation only; no code, setting or data changed.
  - Verified: 919 tests passed, 5 skipped (the loaded dataset lacks what they need); Ruff clean. Reproduced with scripts: a skipped verifier check and a model origin that differs from correlation both finish with no review reason; a `config_diff` that is not an old/new pair fails the change analyser; the log digest has no dates across midnight; gaps in the injection filter and masking.
  - Corrected `docs/REAL_DATA_DESIGN.md`: exports need at least 8 hours before the report time (6 h look-back plus 2 h baseline), not 3. Added two rules: retire catalog services instead of deleting them, and fix confirmations expire after 15 minutes.
  - Not checked: the page in dark mode (the preview only renders light). No load or attack test was run.
  - Rollback: delete `docs/history/IMPROVEMENT_PLAN.html`, this entry and the matching line under Next steps.
- 2026-12-21: Two cause names on screen reworded (`CATEGORY_NAMES` in `ui/text.py`; approved by the owner). AUTH_KEY_MISMATCH reads "A key or secret does not match", ADDRESS_POOL_EXHAUSTED "No free network addresses or ports left". The old names spoke of login tokens and DHCP only, which was wrong for INC-2004 and INC-2655. Codes and stored data are unchanged.
  - **Checks:** the test failed first; host 1,280 passed, 3 skipped; Docker 1,274 passed, 9 skipped; Ruff clean.
  - **Rollback:** restore the files from `reports/backups/names_before_20261221/`.
  - **Demo rebuilt** on 2026-12-21 (api and ui): healthy, all 123 code files match, data unchanged. Both names seen on INC-2004 and INC-2655.
- 2026-12-21: Second batch of the launch review (findings 21 to 23, list approved by the owner). Documentation only, apart from one path in a docstring and one in a comment:
  - **Deleted:** four old pages in `project html documents/` (still in git: two copies of the gap audit, the old architecture page, the 25 November roadmap), and two more audit copies and `RCA_Workflow.png` in `reports/` (not in git).
  - **Moved out** to `Desktop\rca_personal_notes`: the interview guide, the project explainer and the prompt kit.
  - **Moved** to `docs/history/`: `source/`, REVIEW, FEATURE_AUDIT, EDGE_CASE_AUDIT, IMPROVEMENT_REPORT, IMPROVEMENT_PLAN, and entries before 2026-12-19 from this file and PROGRESS.md. No entry was dropped.
  - **Corrected:** the demo script named three incidents the demo does not have. The user guide named one missing incident, and three whose numbers belong to other problems since the 15-day data was loaded. Also tab and step names, log dates and `local-user`.
  - **Rollback:** copy the files back from `reports/backups/docs_before_20261221/`, delete `docs/history/`, and move the three pages back from the Desktop folder. The backup does not hold the three deleted `reports/` files.
  - **Checks:** host 1,280 passed, 3 skipped; Docker 1,274 passed, 9 skipped; Ruff clean; no broken links in the docs. INC-2004 and INC-2655 opened in the demo and compared with the script. Not run: step 5 of the script (invalid key) and a new live analysis.
- 2026-12-21: First batch of the launch review (findings 3, 8, 9, 13-16, 18 and 24, approved by the owner):
  - **Saved reports (3, 15):** `incident.open_saved` loads the latest run through `GET /dashboard` and `GET /runs/{id}`, once per visit. A run still going can be followed after a reload. The pages use `st.navigation` with their own addresses, and `?incident=` names the incident.
  - **Form (8, 16):** checked before sending, keeps what was typed, India time, `5001` means `INC-5001`. Refusals from the API show their reason. The status form keeps its note too.
  - **Ticket text (9):** `GET /incidents` also returns `symptom` (added field; no schema change).
  - **Words and look (13, 14, 18, 24):** `severity_name`, `person` and `readable` in `ui/text.py`; the logo and tab icon are SVG text in `ui/style.py`. Stored data is unchanged: masking codes are reworded only on the page. Updates without a name are now saved as `Unnamed user`; older `local-user` ones read the same.
  - **Checks:** host 1,280 passed, 3 skipped; Docker 1,273 passed, 9 skipped (before the last database test was added); Ruff clean. Looked at in a browser on `rca_test`, desktop and phone size; test rows removed. No Gemini requests.
  - **Not done:** the time zone is still fixed to India; titles in lists can still hold masking codes; the table and picker still shorten long titles.
  - **Rollback:** restore the files from `reports/backups/screens_before_20261221/` and delete `tests/unit/test_ui_app.py`.
  - **Demo rebuilt** on 2026-12-21 (api and ui): healthy, all 123 code files match, incidents, logs, runs, reviews and documents unchanged. A saved report, the dashboard and Learned fixes opened in the browser.
- 2026-12-21: Database version check added (finding 12, migration approved by the owner):
  - **Migration 0008:** `rca_app` may read `app.schema_version`, nothing more. `check_schema` in `db/migrate.py`, called by `build_deps`, stops the start when a shipped migration is missing and names `rca-migrate`. The evaluation and `scripts/try_agents.py` use the same check. A database ahead of the code is accepted.
  - **Test fix:** the fake repository in `test_rca_service.py` had no `fail_orphan`, so the shutdown change of the entry below failed there now and then. Fixed; 12 repeats under load pass.
  - **Checks:** host 1,264 passed, 3 skipped; Docker 1,258 passed, 9 skipped; Ruff clean. Checked read-only against the demo database, which is still at version 7: refused with the right message.
  - **Rollback:** restore the files from `reports/backups/version_before_20261221/`, delete the migration file and `test_schema_check_db.py`, and run `REVOKE SELECT ON app.schema_version FROM rca_app;`.
  - **Demo updated 2026-12-21:** migration 0008 applied, api and ui rebuilt; both healthy with the new limits, data unchanged (62 incidents, 935,656 log lines, 9 runs). No analysis was run on the new build.
- 2026-12-21: Findings 10, 11, 16, 19 and 21 of the production audit fixed (approved by the owner):
  - **One API process (10):** `claim_database` in `db/pool.py` holds a PostgreSQL advisory lock while the API runs; a second one stops with a clear error. Limit: a database restart drops the lock unnoticed.
  - **Shutdown (11):** `RCAService.shutdown` waits up to 30 s for running analyses, then marks those and queued ones failed. `stop_grace_period` is 45 s.
  - **Containers (16):** `docker-compose.yml` sets memory limits (db 3 GB, api 2 GB, ui 1 GB), log rotation (5 files of 10 MB), no extra privileges for api and ui, and a health check for the ui. The file system stays writable.
  - **Screens (19):** `tests/unit/test_ui_screens.py`; dashboard 95 %, review 90 %, evidence 84 % covered (0, 30 and 0 before).
  - **Invalid confidence (21):** `NaN` from the model becomes 0 instead of failing the run.
  - **Checks:** new tests failed first, and five deliberate breaks in the screens were caught. Host 1,259 passed, 3 skipped; Docker 1,253 passed, 9 skipped; Ruff clean. A hardened API container on `rca_test` started, refused a second one, and finished a running analysis after the stop signal. No Gemini requests. Running the Docker tests recreated the demo's database container with the new limits (a clean stop of about a second); its data volume and counts are unchanged (62 incidents, 935,656 log lines, 9 runs).
  - **Finding 12:** done afterwards, see the entry above.
  - **Rollback:** restore the files from `reports/backups/ops_before_20261221/` and delete the two new test files.
  - **Demo:** updated with the entry above.
- 2026-12-21: Unsafe settings and the dependency-loop crash fixed (findings 8 and 9 of the production audit, approved by the owner):
  - **Settings:** `config.py` checks ranges (`REVIEW_CONFIDENCE` 0.6 to 1, limits and pool sizes at least 1, shares up to 1, the window within 6 hours) and refuses `change-me` and `replace-me` secrets. The masking secret is now read at every API start, also with the model off. Errors name the setting and never print a value.
  - **Loop:** `routing.py` no longer follows services that call each other in a ring.
  - **GitHub checks:** `checks.yml` swaps the example passwords for its own; otherwise every database test would be skipped there. Not run on GitHub yet.
  - **Checks:** 22 new test cases failed first. Host 1,238 passed, 3 skipped; Docker 1,232 passed, 9 skipped; Ruff clean. `.env`, the real-data copy and the GitHub values all load. No setting, default or signature changed, and no Gemini requests.
  - **Effect:** a setup that still uses the example passwords stops starting until `.env` is changed. A database made with them needs its passwords changed too.
  - **Not done:** misspelled setting names are still ignored without a warning.
  - **Rollback:** restore the files from `reports/backups/settings_before_20261221/`, and in `services/deps.py` move the `secret = ...` line back under `if use_llm ...`.
  - **Demo:** api and ui rebuilt and restarted on 2026-12-21; both fixes are live and the row counts are unchanged.
- 2026-12-21: Dropped error groups fixed (finding 3 of the production audit, approved by the owner):
  - **Cause:** log analysis kept the 15 earliest error groups and did not say it left any out. The log tool's own cap of 40 said so, but also kept only the earliest.
  - **Fix:** `agents/log_analysis.py` and `tools/log_tools.py` keep the earliest and the loudest groups. Leaving any out sets `truncated`, which already sends a run to review. No limit, setting, schema or signature changed.
  - **Checks:** three new tests failed first. Host 1,215 passed, 3 skipped; Docker 1,210 passed, 8 skipped; Ruff clean. Groups, origin and suspects are identical for all 62 demo incidents, for the normal and a 6-hour window (at most 13 groups). Query time unchanged. No Gemini requests.
  - **Effect:** more reports from very busy windows go to review.
  - **Rollback:** restore the files from `reports/backups/groups_before_20261221/`; `tests/integration/test_log_tools_db.py` and `schemas/findings.py` (a comment) are not in it: remove the new test by hand.
  - **Demo:** api and ui rebuilt and restarted on 2026-12-21; the fix is live and the row counts are unchanged.
- 2026-12-21: Masking gap fixed (finding 1 of the production audit, approved by the owner):
  - **Cause:** the key patterns needed the key word to start the name, so `DB_PASSWORD=...` was stored and sent as it was. Headers, cookies, signed links and several key formats had no pattern.
  - **Fix:** `privacy/masking.py` only, so import, knowledge base, review comments and the gateway all get it. No setting, schema or signature changed. The rules are in DESIGN.md §9.
  - **Checks:** host 1,212 passed, 3 skipped; Docker 1,207 passed, 8 skipped; Ruff clean. All 3,550 distinct messages and 1,724 other texts of the demo database mask exactly as before. No Gemini requests and no new analysis were made.
  - **Effect:** a value after a secret-like name is hidden even if harmless, e.g. `session_id=...`.
  - **Rollback:** restore `masking.py` and `test_masking.py` from `reports/backups/masking_before_20261221/`.
  - **Demo:** api and ui rebuilt and restarted on 2026-12-21; the new masking is live and the row counts are unchanged.
  - **Pending:** check the masking on real exports; the other findings of the audit.
- 2026-12-21: `rca-purge` added (finding 16, approved by the owner):
  - **What:** `src/rca/db/purge.py` and its entry in `pyproject.toml`. Limits: checkpoints 7 days, unreviewed runs 90, model answers 30; imported data only with `--imported-days`. No schema change, new dependency or new right for the API's role.
  - **Choices:** the list and the deletion share one condition per rule, and the list runs on a read-only connection. Imported data ages by its own date, because imported tickets and changes do not store when they were loaded. An expired ticket with a run waiting for review stays and is reported.
  - **Verified:** 13 new tests failed first; each of seven deliberate breaks was caught. Host: 1,152 passed, 3 skipped. Docker: 1,147 passed, 8 skipped. Ruff clean. Deletion ran only in `rca_test`, rolled back.
  - **Demo:** listed only, nothing to delete, counts unchanged. The image `rca-app:local` was rebuilt so the Docker command works; `api` and `ui` were not restarted.
  - **Backup check:** `rca_before_medium_20261220_010111.dump` restored into a scratch database with the same counts and log checksum as the demo; the scratch database was dropped.
  - **Rollback:** delete `src/rca/db/purge.py` and `tests/integration/test_purge_db.py`; restore the other files from `reports/backups/purge_before_20261221/`. Deleted data comes back only from a backup.
  - **Open:** login; how long real data may be kept.

- 2026-12-20: Medium findings 7 to 15 of the code audit fixed (approved by the owner):
  - **7, silent failures:** closing a run is tried twice; a run whose result still cannot be saved is logged with its run ID.
  - **8, retired model:** a 404 raises `LLMModelNotFound` and the fallback model is asked.
  - **9, picker:** newest incidents first, the newest 500 if there are more. The API's order is unchanged. Older ones cannot be picked; a search is not built.
  - **10, masking:** the email pattern starts only where a run of address characters starts. Addresses of any length are still masked, with the same placeholders.
  - **11, stale vectors:** the stored hash covers the text, the embedding model and the chunk settings. The next knowledge-base load embeds everything once. Learned documents are embedded again when the model changes; a new chunk size does not re-split them.
  - **12, drafts:** migration `0007_one_open_draft.sql` allows one open draft per incident; a second one gets a 409.
  - **13, change IDs:** an imported `CHG-` number is kept unless another system already used it; then it gets a fixed number. The audit suggested putting the source in every ID, but that would hide the number engineers know. `details.source` is new.
  - **14, look-back:** stops once half of the run's time is gone and asks for review.
  - **15, tests and CI:** tests for the test-split guard (each of four deliberate breaks was caught) and `.github/workflows/checks.yml`. Other files named in the finding still have few or no tests.
  - **16, open:** login, SQL counts and deleting old data are not done. The dashboard figures take about 0.05 s with 2,000 incidents and 0.4 s with 10,000, so the counts stay in Python. Login and deletion need the owner's decision.
  - **Verified:** 1,135 tests pass on the host (3 skipped), 1,130 in Docker (8 skipped); Ruff clean. The CI steps were rehearsed on Windows in a clean copy with an empty database and the placeholder settings: 1,132 passed (6 skipped). The workflow itself has not run on GitHub. The new tests failed before the fixes, except the test-split guard tests, which cover existing behaviour.
  - **Live:** migration 0007 applied to the demo database; `api` and `ui` rebuilt and restarted; health ok, row counts unchanged (62 incidents, 935,656 log lines, 9 runs). Backup `reports/backups/rca_before_medium_20261220_010111.dump` (24 tables listed, not restored); previous image `rca-app:before-medium-fixes`. No Gemini requests.
  - **Rollback:** restore the files in `reports/backups/medium_fixes_before_20261220/`; delete `0007_one_open_draft.sql`, `checks.yml` and the test files `test_ingest.py`, `test_ui_sidebar.py` and `test_eval_guard.py`. Where the migration was applied: `DROP INDEX app.kb_drafts_one_open; DELETE FROM app.schema_version WHERE version = 7;`.

- 2026-12-20: Five High findings of the code audit fixed (approved by the owner):
  - **Gemini stays off for real data:** a `GEMINI_API_KEY` in the shell overrode the blank key in `config/real.env`. That file now sets `LLM_ENABLED=false`, and the `api` service reads it as a second `env_file` through the new Compose variable `API_ENV_FILE`. The demo is unchanged, and `LLM_ENABLED` in `config/rca.env` still works.
  - **Stuck review:** if the database failed after a review was stored and before the run closed, the run stayed `awaiting_review` and a later, different decision was lost. The next review request now closes the run with the stored decision and then records the new one if it differs.
  - **Fact check:** "partially" or "unsupported" with no claim or step named now gives `needs_human`; it used to pass as `ok`.
  - **Wide outages:** `get_deploy_events` no longer refuses more than 10 services. The row limit stays.
  - **Learned fixes:** after a re-seed, draft numbers continue above the highest `LRN-` document, so a new fix cannot replace an old one.
  - **Verified:** 1,099 tests pass on the host (3 skipped), 1,094 in Docker (8 skipped); Ruff clean. The nine new test cases failed before the fixes. `docker compose config` gives `LLM_ENABLED` false for the real-data copy even with both variables set in the shell, and true for the demo.
  - **Not done:** no live Gemini run, so the share of reports sent to review by the fact-check change is not measured. Findings 6 and 16 to 20 are open.
  - **Live:** `api` and `ui` rebuilt and restarted; health ok, row counts unchanged.
  - **Rollback:** restore the files in `reports/backups/high_fixes_before_20261220/` to the same paths; image `rca-app:before-high-fixes`. No schema or data change.

- 2026-12-19: Step 6 of the improvement plan, Part A: preparation for a trial with real exports (approved by the owner):
  - **Look-back:** if a longer log window cannot be read, usually because the query passes 5 seconds, log analysis keeps the last window that worked and the report goes to review. Before, the whole run failed. A failure of the first query still fails the run.
  - **Import report:** for logs it now shows the time range, the share of error lines with a trace ID and with an error code, and the share of lines with a response time.
  - **Data rule:** "synthetic data only" now allows masked real data in the separate copy (`config/real.env`) with Gemini off. Changed in CLAUDE, REQUIREMENTS, SECURITY, AGENTS, README, ARCHITECTURE and the user guide.
  - **Measured** on 3.2 million made-up lines (400,000 an hour) in a temporary database, since dropped: slowest query 0.8 s for 40 minutes, 2.3 s for 2 hours, 4.7 s for 6 hours.
  - **Verified:** 1,090 tests pass on the host (3 skipped), 1,086 in Docker (7 skipped); Ruff clean; the no-model evaluation is unchanged (top-1 37/44). Live app restarted: row counts unchanged, saved runs open. No Gemini requests.
  - **Not done:** Part B, the trial itself. No real export has been seen.
  - **Rollback:** files in `reports/backups/step6_before_20261219/`; image `rca-app:before-step6`. No database change. Backup `reports/backups/rca_before_step6_20261219_230734.dump` (24 tables listed, not restored).

- 2026-12-19: Step 5 of the improvement plan: service catalog and import command (approved by the owner):
  - **Catalog:** services and error codes moved from `taxonomy.py` to `src/rca/catalogs/demo.toml`; `RCA_CATALOG` names another file. Model schemas, depths and callers are identical to before. Retired services stay readable and are not offered for new work.
  - **Import:** `rca-import` (`src/rca/importing/`) loads logs, changes, incidents and runbooks from CSV or JSON through a mapping file; migration `0006_imports.sql`. Examples in `config/examples/`; steps in README "Your own data".
  - **Separate copy:** `config/real.env` starts a second Docker project, `rca-real`, with its own database and the model off.
  - **Safety:** the demo loader refuses a database with imported data; the app and the import refuse a database of another catalog; more than 2,000 distinct messages in a window ask for review.
  - **Verified:** 1,086 tests pass on the host (3 skipped), 1,082 in Docker (7 skipped; run before a last change to one error message in `rca-seed`); Ruff clean; the no-model evaluation is unchanged (top-1 37/44). One UI test timed out once while images were building, and passed when the suite ran alone.
  - **Trial with made-up exports** (212,467 log lines for a system the app had never seen, in a throwaway project, model off): loaded in 49 s, a repeat added nothing, a bad file loaded nothing, no raw address stored, right cause and service (DB_POOL_EXHAUSTION, payment-api, 0.40, sent to review).
  - **Live:** migration applied, row counts unchanged, saved runs open. No Gemini requests.
  - **Not done:** no real export has been tried. Queries on real volumes are not measured. An already stored change or ticket is not updated by a later export.
  - **Seen:** digits inside random order IDs were masked as card numbers 3 times in 212,467 lines.
  - **Rollback:** files in `reports/backups/step5_before_20261219/` (also remove `src/rca/importing/`, `src/rca/catalogs/`, `src/rca/db/catalog.py`, `src/rca/db/migrations/0006_imports.sql`, `config/examples/`, `config/real.env` and the three new test files); image `rca-app:before-step5`; the database additions can stay. Backup `reports/backups/rca_before_step5_20261219_223914.dump` (23 tables listed, not restored).

- 2026-12-19: Step 4 of the improvement plan: checks before every commit (approved by the owner):
  - **Added:** `.githooks/pre-commit` runs Ruff and every test and stops the commit if one fails. Turned on in this copy with `git config core.hooksPath .githooks`. It warns when the database is off or when changed files are left out of the commit.
  - **Verified in a separate repository without a database:** a clean commit went through; a failing test, a Ruff error and a formatting error each stopped it; both warnings appeared. Run once in this folder without committing: 1,000 passed, 3 skipped, 101 s.
  - **First commit:** stage the script with `git add --chmod=+x .githooks/pre-commit`. Windows does not need the mark, but Linux and macOS ignore the script without it.
  - **Not done:** no GitHub workflow, since nothing is pushed. A clean copy without `.env` or a database passed 928 tests, so the fast tests should need no secrets there.
  - **Rollback:** `git config --unset core.hooksPath`, delete `.githooks/`, and restore the edited files from `reports/backups/step4_before_20261219/`.

- 2026-12-19: Step 3 of the improvement plan: stronger filter and masking, protected history and daily count (approved by the owner):
  - **Instruction filter:** checks the whole text at once on a copy without invisible characters, so split and disguised phrases are caught; new English phrases, and the basic one in Spanish, French, German and Hindi.
  - **Masking:** US phone numbers, Slack-style tokens, private keys, passwords without a digit, public IPv4 addresses that do not look like versions (destinations included, the owner's choice), and structured fields by name (`source_ip`, `db_password`). The last one was not in the plan: 922 stored lines hold an unmasked `source_ip`.
  - **Speed:** a long run of spaces could stall one older filter pattern (the `<untrusted` tag) and two of the new drafts for over 10 s; fixed, with tests. Masking a log line takes about 1.6 times as long as before (about 30 s for 936 k lines).
  - **History:** migration `0005_append_only_history.sql` takes UPDATE on `human_reviews`, `llm_calls` and `tool_calls` away from `rca_app`. Applied to the live database.
  - **Daily count:** a reload keeps today's Gemini requests.
  - **Verified:** 1,000 tests pass on the host (3 skipped), 996 in Docker (7 skipped); Ruff clean; the no-model evaluation on a rebuilt, newly masked test database is unchanged (top-1 37/44).
  - **Live check (5 requests):** INC-2164 named the right cause and service (BAD_CONFIG_DEPLOY, firewall), and the raw address was not in the text sent to the model. The fact check rejected the first summary, so the report was rewritten, capped at 0.40 and sent to review, also because the rewrite was not fact-checked (the first live case of that step 1 reason). The rejected claim did not mention the address, and earlier evaluations did the same to INC-2258 and INC-2049; one run cannot rule out an effect.
  - **Not done:** live rows keep their old masking until the next reload. Names, employee IDs and organisation formats still pass. Scores with the model were not measured.
  - **Rollback:** files in `reports/backups/step3_before_20261219/`; image `rca-app:before-step3`; `GRANT UPDATE ON app.human_reviews, app.llm_calls, app.tool_calls TO rca_app;` as `rca_owner`; database backup `reports/backups/rca_before_step3_20261219_220656.dump` (row counts checked, not restored).

- 2026-12-19: Step 2 of the improvement plan: lower limits and Gemini controls (approved by the owner):
  - **Limits:** POSTs 30 to 10 a minute, analyses queued or running 10 to 5, tokens per run 25,000 to 18,000 (the plan said 15,000, but an earlier evaluation peaked at 15,057), daily stop 90 % to 50 % of `LLM_RPD` per model. Calls per run stay at 5. Runs already waiting for review keep their old token limit.
  - **Off switch:** `LLM_ENABLED=false` in `config/rca.env`, then `docker compose up -d api`. `rca-eval` refuses to run with the model off unless `--no-llm` is given.
  - **Pause:** after `LLM_PAUSE_AFTER_FAILURES` *(5)* failures in a row a model is left alone for `LLM_PAUSE_S` *(300)*, then one request tests it. Per model, in memory. Off in `rca-eval`.
  - **Warnings in the API log:** refused POSTs, a full queue, 40 % of the daily quota (`LLM_RPD_WARN_FRACTION`), the daily stop, a pause starting or ending. No alert channel. Refused fix approvals will be logged when fixes exist (step 9).
  - **Verified:** 944 tests pass on the host (3 skipped), 940 in Docker (7 skipped); Ruff clean; no-model evaluation on 52 incidents unchanged (top-1 37/44). Live with the model off: INC-2643 right (ADDRESS_POOL_EXHAUSTED, dhcp-server, 0.40, sent to review), no requests sent; the 11th POST in a minute got 429 and one warning. Then turned back on.
  - **Only seen in tests:** the pause, the quota warnings and the full-queue warning.
  - **Evaluation size:** 250 requests per model a day do not cover all 62 incidents (about 255); 52 need about 215.
  - **Rollback:** files in `reports/backups/step2_before_20261219/`; retag `rca-app:before-step2` as `rca-app:local`.

- 2026-12-19: Step 1 of the improvement plan: a test database and four fixes (approved by the owner):
  - **Test database:** tests run in `rca_test`, built by `tests/conftest.py` on first use with the medium IT dataset. They no longer write to the demo database or depend on which dataset it holds. The Docker test service also mounts `db/` read-only.
  - **Skipped fact check:** a report the model wrote goes to review if the verifier's model check did not run.
  - **Moved origin:** a report that names a different starting service from correlation goes to review, and the reason names both. The model's answer is kept.
  - **Change records:** a `config_diff` value that is not an [old, new] pair is shown as it is. It used to fail the run, or be misread as an old and a new value.
  - **Times:** prompts give log times with their date when the window covers more than one day. Prompts within one day are unchanged, so their cached answers still match.
  - **Verified:** 932 tests pass on the host, 3 skipped (shop documents); Ruff clean. The no-model evaluation on the 52 medium incidents gives the same answers and scores before and after (top-1 37/44).
  - **Live check with the model (9 requests):** both diagnoses matched their labels. INC-2513, whose window crosses midnight UTC, completed (MQ_CONSUMER_LAG, mail-gateway, 0.95) and its prompts carried dates. INC-2004 (SEV1) paused for review (AUTH_KEY_MISMATCH, mfa-service, 0.95) after one server error was retried. Both fact checks ran and both origins agreed with correlation, so the two new review reasons have only been seen in tests.
  - **Not measured:** scores with the model over a full evaluation. Runs with the model will ask for review more often, for example when a rewritten report uses the last call.
  - **Rollback:** the files as they were are in `reports/backups/step1_before_20261219/`; retag `rca-app:before-step1` as `rca-app:local`. The database is backed up in `reports/backups/rca_before_fixes_20261219_212618.dump` (not restore-tested).

- 2026-12-19: Look-back for late-reported faults, and a 15-day data size (both requested by the owner):
  - **Look-back:** `log_analysis` moves the window's start back in `WINDOW_WIDEN_MIN` steps while a non-benign code repeats (3 lines or more) in its first 10 minutes, up to `WINDOW_MAX_HOURS` and never past the tools' 6 h. Correlation, the latency baseline and the change lookback follow the new start. No extra model call; an on-time incident normally costs no extra query. `LogFindings.started_earlier` (new, default false) adds a review reason when the limit is reached.
  - **Data:** `--scale large` spreads the medium incidents over 15 days (shop 780,431 lines). For IT it also adds ten problem types, below.
  - **Verified:** replayed through the real log agent in memory on both large datasets (92 incidents): on time, no window moved; reported at least 30 minutes late, 89 of 92 reached the onset. The 3 misses log too few coded errors. 857 unit and security tests pass; 67 database tests skipped (Docker was off).
  - **Loaded 2026-12-19** (owner approved): `large` IT data is in the database (80 s to generate and load; log table 299 MB). Earlier runs, reviews and eval results were cleared; the backup is `reports/backups/rca_before_15_days_20261219_170925.dump`, checked by restoring it and comparing the row count of every table. Before the load, 921 tests passed against the `medium` database, 3 skipped (shop documents).
  - **Checked on the 15-day database:** log analysis plus correlation takes a median 0.03 s on time and 0.06 s late (no model); 49 of 52 late reports reached the onset and all 52 named the same origin as on time. Three live runs matched their labels in 8.6, 17.8 and 31.2 s (INC-2142, INC-2522, INC-2094; the last went to review).
  - **Evaluated 2026-12-19 on the 15-day data:** top-1 43/44 with the model, 37/44 without (EVALUATION.md).
  - **Ten new IT problem types** (`IT_ADDED_KEYS`, only in `large`; `medium` logs, incidents and labels are byte-identical) with eight known issues, KI-121 to KI-128, and ten error codes. Measured in a separate database: 0/8 right without the documents, 7/8 with them; 2/2 hidden causes stayed UNKNOWN. 
  - **Loaded into the live database 2026-12-19, approved by the owner:** 62 incidents, 935,656 lines, 196 changes, 61 documents. Two live runs: INC-2446 right (KI-124), INC-2655 left UNKNOWN and sent to review.
  - **Rollback:** restore `reports/backups/rca_before_new_types_20261219_191158.dump` (restore tested, all table counts matched) and retag `rca-app:before-new-types` as `rca-app:local`.
  - **Quota:** the load reset the local request counter, so until 2026-12-20 13:30 IST it shows about 327 fewer requests than were really sent.
  - **Pending:** a late report through the UI; the full system on all 62 incidents. (The database tests now have their own `medium` database, so the loaded size no longer matters.)

## Known issues / risks

- IT dataset (2026-12-17): the model's service list holds all 27 services (shop and IT), so it could name a shop service on an IT incident; grounding and the origin check catch a service with no logs, but it was not measured separately. The log-analysis prompt's format example still uses shop services (left alone to keep the prompt version and cache).
- IT look-alikes (2026-12-17): retrieval misses fixed the same day (change details and code-less warnings in the query, a reserved text-only slot); KI-120 is now retrieved, but the no-model baseline still chooses the code-matched document, and the model has not been re-run on the new query (quota). A report that cites only logs, or hesitates between two categories, can still turn a right diagnosis into UNKNOWN (INC-2162). The shop retrieval numbers were not re-measured after the query change.
- TC-17 fails on INC-2183: log analysis checks one sample message per (service, level, code) group, so a planted line inside a group of ordinary code-less warnings is never examined or counted. It does not reach a prompt (TC-19 passes). Fixing it means checking every line of such groups, not just the sample.
- Fixed 2026-12-19: a reseed used to empty the daily quota counter (`app.llm_calls`). It now keeps today's requests.
- Shop evaluation results in EVALUATION.md no longer match the seeded data; reseed with `DOMAIN=shop` to compare.
- `scripts/edge_case_audit.py` uses shop incident INC-2058 and `ext-payment-provider`; it needs the shop data (or an IT rewrite) to run.

- Phase 3 of the dashboard plan is not started: confidence calibration (99 % reports), feeding reviewed diagnoses back into the knowledge base, review ageing and SEV1 open-too-long flags, MTTR and reopen metrics from `incident_status_events`.
- Status changes in one browser tab reach other open tabs on their next auto-refresh (10 s), not instantly; true push would need websockets.
- `changed_by` and `reviewer` are typed labels. Anyone can type any name; this needs authentication before a shared deployment.

- Audit findings not yet fixed (low priority, 2026-12-17): `incident_overview` may want an index on `analysis_runs (incident_id, run_mode, started_at DESC)` once runs pile up (not measured); `data_gen/kb_generator.py` is 773 lines of template data.
- The POST rate limit and run-queue bound are per API process; more than one process would need a shared counter.

- Success criterion half met. The second test run (2026-12-01) puts the full system ahead of the no-LLM baseline on fix coverage (0.88 vs 0.83 action-only, 0.93 vs 0.88 full step), but top-1 still ties at 17/17. Top-1 needs harder (real) incidents to separate them. It was the test split's second use, so it confirms the fix rather than giving a fresh held-out result.
- RPM/RPD and the billing state (D1.1) are the owner's to confirm on AI Studio.
- Docker Desktop must be running for the DB steps and integration tests (they skip otherwise).
- Reseeding wipes runs and reviews, and since 2026-12-01 their LangGraph checkpoints; fine for the POC, noted for the demo.
- Ambiguous incidents come back at 0.95 confidence. The competing-evidence trigger now sends 4 of the 6 to review (confirmed live on the 2 dev ones); INC-2470 and INC-2825 show no second signal and still finish unreviewed.
- Mean LLM calls per run is 4.1 on dev (target ≤ 4) and retrieval p95 was 354 ms in the last dev run (target ≤ 300 ms, 215 ms on the test run). Both within the hard limits; watch them in the pilot.
- Back-to-back runs spend about half their time waiting on the rate limiter (12 requests a minute); an eval batch of 25 incidents takes roughly 8–10 minutes.
- On clean synthetic data the no-LLM baseline already gets 15/15 dev categories and tied on test; EVALUATION.md and the manager summary say so. (R98)
- The frozen test run and the live dev runs used the old log wording; the model has not run on the plain-English messages yet. Dev retrieval and the no-LLM baseline are unchanged.
- `reports/` is git-ignored, and the runs behind the reported numbers are gone from the database (re-seeding clears runs). The report files are the only record.
- Test incidents clutter the incident picker: the audit, the integration tests and the custom-incident form all write into the shared database, and nothing can delete a custom incident short of a re-seed.
- Reviews and the one-run-per-incident rule are guarded by process locks, which hold only while the API runs as one process (the Dockerfile starts one uvicorn worker). More workers would need a database-level guard. Since 2026-12-21 a second API process on the same database refuses to start.
- The integration tests assume the database holds the medium seed-42 dataset in `data/`, and `test_retriever_db` re-ingests `data/kb` into the shared database. On 2026-11-30 the database held a small dataset, so 4 failed; re-seeded the same day (40 incidents, 153,854 lines, 52 documents, all runs cleared) and they pass.
- Review comments stored before 2026-12-01 are unmasked; new ones are masked (decisions log). A re-seed clears the old ones.

## Prompt changes

| Date | Prompt | Version | Change |
|---|---|---|---|
| 2026-11-29 | judge | v1 | new: correctness and groundedness rubric for the LLM-judged sample |
| 2026-11-30 | solution | v3 | each fix step gets where, how, check and the kb: reference it came from, copied from a document's Resolution when shown; checked live on 5 dev incidents: all 15 steps filled and sourced, 21/21 schema-valid |
| 2026-11-29 | solution | v2 | build the fix from a document's "Resolution:" text when it is shown, keeping each step that applies (after the test run; checked on dev) |

## Next steps

- Owner: decide on [docs/history/IMPROVEMENT_PLAN.html](docs/history/IMPROVEMENT_PLAN.html). Proposed start: commit and back up, then fix the two review gaps (skipped verifier check, differing origins).
- Owner: for step 6 Part B, provide a sample export (about 100 lines per file, personal data removed), the service list with dependencies and teams, 5 to 10 past incidents with the confirmed cause (kept out of the imported files), and your organisation's permission to hold the data. Part A of [docs/REAL_DATA_DESIGN.md](docs/REAL_DATA_DESIGN.md) is built (2026-12-19); Part B, simulated fixes, needs its own approval and a change to RULES 12.
- Owner: confirm RPM/RPD and that no billing account is linked (D1.1).
- Owner: rehearse the demo twice, record the backup capture, decide on the pilot (docs/manager_summary.md).
- Owner: decide whether the reports EVALUATION.md cites go into the repository (`reports/` is git-ignored). The working tree was committed as `36b38d5` on 2026-12-01 (local, not pushed).
- Done 2026-12-01: second test run (`test-20261201T110612Z-llm`, `test-20261201T111420Z-nollm`), reported in EVALUATION.md next to the first.
- Open fix-coverage misses on test: *extend broker volume* (both DISK_FULL incidents) and *restore DB_POOL_MAX* (INC-2235, worded "set DB_POOL_MAX back to 50").
- No quota needed: time a cold start; decide whether custom incidents need a delete or hide action.
- Pilot: an ambiguity signal for concurrent faults that leave no second change and no error code outside the failure chain (INC-2470, INC-2825 still finish unreviewed). Candidates: a second relevant KB document with a different category and a close score, or a latency shift on a service outside the chain. Tune it on real incidents, not on this test split, which has now been looked at.
- Code audit (2026-12-01, `reports/CODE_AUDIT_2026-12-01.html`): all 18 findings fixed, except a CI job (11) and expiry for `app.llm_cache` (15, see the decisions log). Findings 8, 13 and 15 need approval (re-seed, deleting code, stored data).
- Improvement review (2026-12-01): [docs/history/IMPROVEMENT_REPORT.md](docs/history/IMPROVEMENT_REPORT.md) lists the open weaknesses with file references and a suggested order. The four confirmed workflow bugs (§2.7, §2.8, §2.10, §2.11) are fixed (decisions log, 2026-12-01). Next in the suggested order: the rest of step 1 (hide raw errors, check the masking secret at startup); masking review comments and the 409 on a duplicate incident are done (code audit, above). Items marked "needs approval" change schema, grants or stored data.
- Done 2026-12-01: dev run with the LLM after the four fixes (`reports/eval_dev-20261201T104546Z-llm.md`), compared with `eval_dev-20261129T121711Z-llm.md`.
  - **Answers:** all 15 incidents give the same category and origin; the unknowns still abstain (2/2); Recall@5 is 0.92 (was 0.91); fix coverage is 0.69 (unchanged).
  - **Review:** the same 6 of 15 runs go to review.
  - **What the fixes did on dev:** the two unknowns ran the expanded search with the model's rewrite and stayed UNKNOWN, so the code-match-only rule holds with the model too. INC-2672 regenerated once, with a call left, the normal path. No dev incident has an `unclear` or `multiple_independent` pattern, and none ran out of calls before a revision, so the new review reason and the `needs_human` downgrade are covered by unit tests only.
  - **Caveats:** 11 of the 15 incidents replayed cached answers from the first attempt of this run, on the same code; 14 new requests were sent. The latency figures are therefore not comparable.
  - **Interruption:** the first attempt stopped at incident 12 when all containers were removed and recreated at 10:43 UTC from outside this session. The data volume was kept. Its INC-2143 run was left `running`; reading it or the next API start marks it failed.
