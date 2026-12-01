# Progress log

Single place to see where the project stands. Newest entries on top.

## Status

**Phase:** POC done (Day 4). **Update 2026-12-01:** a second test run (commit `36b38d5`) meets every metric target, and the full system now beats the no-LLM baseline on fix coverage (0.88 vs 0.83 under the same rule) while tying on top-1. The rest of this paragraph describes the first run. The test split ran once with a frozen configuration. It met every metric target except automatic fix coverage, but the full system did not beat the no-LLM baseline, which the success criteria ask for: it tied on top-1 and trailed on fix coverage. One weakness found in the error analysis (fix steps) was fixed afterwards and checked on dev; the other (ambiguous incidents not flagged for review) is partly fixed: 4 of 6 now go to review, confirmed live on the 2 dev ones. Since then the synthetic log messages were rewritten in plain English; checked without the model only. Nothing after `9b1abf1` is committed yet.

| Area | State |
|---|---|
| Test split (25, once, `18de195`) | top-1 17/17 · top-3 21/21 · origin 25/25 · abstention 4/4 · citations 100 % · p50 6.7 s, p95 36.5 s · 3.9 calls/run |
| No-LLM baseline (same 25) | same accuracy; better automatic fix coverage (0.83 vs 0.57); reviews every report |
| Second test run (2026-12-01, `36b38d5`) | full system: top-1 17/17 · origin 25/25 · abstention 4/4 · fix coverage **0.88** (same rule as before; baseline 0.83), 0.93 with where and how (baseline 0.88) · review 10/25 · p50 9.1 s, p95 13.3 s |
| Open weakness | ambiguous incidents answered at 0.95; a review trigger added after the test run catches 4 of 6 on recorded runs and both dev ones live (TC-06); INC-2470 and INC-2825 still finish unreviewed |
| Not yet measured | the model on the plain-English log wording (dev retrieval and the no-LLM baseline are unchanged) |
| Fixed after the test run | Resolution section shown to the solution: dev hand-checked fix coverage 0.85 → 1.00 |
| Security | injection, masking audit, API fuzz, secrets scan, roles, allow-list; SECURITY.md final, checklist ticked |
| Docs | all final for the POC and updated 2026-11-30; feature audit in docs/FEATURE_AUDIT.md, diagrams in docs/architecture.html |
| Tests | 676 pass (2026-12-01, after the workflow bug fixes; database holds the medium seed-42 data); Ruff clean; edge-case audit 71/71 (before the review fixes) |

### Waiting on you
1. Confirm on AI Studio the RPM / RPD for the two models and that the project has no billing account (D1.1).
2. Rehearse the demo twice (`docs/demo_script.md`) and record the backup capture.
3. Decide when to commit the working tree (and whether the reports EVALUATION.md cites go in with it: `reports/` is git-ignored).
4. Decide whether to spend about 100 requests on a second test run, after the commit. It would confirm the Resolution fix and the new log wording on test.
5. Decide what to do with the notes other sessions left in TASK.md.

## Source docs received

| # | File | What it covers |
|---|------|----------------|
| 12 | [source/12-appendix-code.md](source/12-appendix-code.md) | §10 appendix: docker-compose.yml, app.Dockerfile, DB init scripts (roles, extensions, full schema, grants), gemini_client.py, masking.py |
| 11 | [source/11-research-and-references.md](source/11-research-and-references.md) | §9: time-boxed Day 1 research list, OWASP 2026 note, reference links |
| 10 | [source/10-testing-and-evaluation.md](source/10-testing-and-evaluation.md) | §8: metrics + targets, success criteria, 25 test cases, OWASP mapping, failure drills, demo checklist and flow |
| 09 | [source/09-four-day-roadmap.md](source/09-four-day-roadmap.md) + [overview](source/09-roadmap-overview.png) | §7: the shared context block for AI sessions, Day 1–4 tasks with hours, files, dependencies, verification and definition of done, quota plan per day, the Day 4A/4B prompts (Day 1A–3B prompt text missing from the paste) |
| 08 | [source/08-project-documentation.md](source/08-project-documentation.md) | §6: the project doc set (purpose, contents, when to write each), and templates for RULES.md, AGENTS.md, TASK.md, README.md, REQUIREMENTS.md, outlines for the rest, .env.example, .gitignore, .dockerignore |
| 07 | [source/07-engineering-and-quality-standards.md](source/07-engineering-and-quality-standards.md) | §5: POC-MUST vs LATER per area (functionality, security, privacy, performance, reliability, maintainability, scalability, cost), the pre-demo security checklist, coding standards |
| 06 | [source/06-synthetic-data-design.md](source/06-synthetic-data-design.md) | §4: topology (9 + 1 external services), 12 failure scenarios + 2 hidden unknowns, dataset sizes and difficulty mix, record schemas, how eval data stays separate, reproducible generator |
| 05 | [source/05-system-design-and-architecture.md](source/05-system-design-and-architecture.md) + 5 figures | §3: containers, 5 layers + ports, agent graph, request lifecycle, agent contracts, state + graph wiring, controlled reasoning, RAG pipeline + SQL, DB schema + roles, on-demand agents, error handling, folder layout |
| 04 | [source/04-technology-stack.md](source/04-technology-stack.md) + [diagram](source/04-ports-and-adapters.png) | §2: the full stack with reasons, Gemini model and free-tier details, generateContent vs Interactions, comparisons (orchestration, frontend, embeddings), ports-and-adapters rules for a future ADK |
| 03 | [source/03-business-and-technical-understanding.md](source/03-business-and-technical-understanding.md) | §1: the why, users and their needs, the INC-2041 walkthrough, benefits, in/out of scope, manager pitch and success targets |
| 02 | [source/02-start-here.md](source/02-start-here.md) | One-paragraph design (FastAPI + LangGraph, 4 core + 3 conditional agents, hybrid search on pgvector + full-text, local FastEmbed, Gemini Flash-Lite behind a gateway, Streamlit UI), assumptions, verified facts, realistic trade-offs, scope-cut ladder |
| 01 | [source/01-cover.md](source/01-cover.md) | Cover page: local, multi-agent RCA assistant (read logs → correlate errors → search known issues → propose fix), 4-day POC |

Review findings per doc, and the status of each earlier finding: [REVIEW.md](REVIEW.md) (112 findings, R1–R112).

## Project docs

All at the repo root, as §3.11 lays out. `docs/` keeps the spec (`source/`), the review and this log.

| Doc | Status | Covers your ask for |
|-----|--------|------|
| [ARCHITECTURE.md](../ARCHITECTURE.md) | final | **architecture** |
| [DESIGN.md](../DESIGN.md) | final | detailed design |
| [REQUIREMENTS.md](../REQUIREMENTS.md) | final | requirements |
| [RULES.md](../RULES.md) · [AGENTS.md](../AGENTS.md) · [CLAUDE.md](../CLAUDE.md) | final | rules for anyone changing the code |
| [DATA_DICTIONARY.md](../DATA_DICTIONARY.md) | final, with an example line per error code | data |
| [TASK.md](../TASK.md) | live | task board + decisions log |
| [TEST_PLAN.md](../TEST_PLAN.md) | final, 595 tests | **testing** |
| [EVALUATION.md](../EVALUATION.md) | final: test run, baseline, error analysis, later dev checks | evaluation |
| [ANALYTICS.md](../ANALYTICS.md) | metrics defined; figures from the test and dev runs | **analytics** |
| [SECURITY.md](../SECURITY.md) | final, checklist ticked | security |
| [README.md](../README.md) | final | front door |
| docs/PROGRESS.md | live | **progress** |
| [FEATURE_AUDIT.md](FEATURE_AUDIT.md) | 2026-11-29, second pass | what is built and what is wrong |
| [architecture.html](architecture.html) | 2026-11-29 | flow and architecture diagrams |
| [EDGE_CASE_AUDIT.md](EDGE_CASE_AUDIT.md) | 2026-11-30 | the running system under bad input, outages and restarts |
| [USER_GUIDE.md](USER_GUIDE.md) | 2026-12-01 | how to use the app, step by step |
| [demo_script.md](demo_script.md) · [manager_summary.md](manager_summary.md) | final | the demo and the one-page summary |

## Change log

### 2026-12-01: Code audit findings 13–18

- **Dead code removed:** an unused evidence model, its helpers, a method that built it, and a response field nothing read.
- **Three new settings** in `config/rca.env`: `RUN_WORKERS`, `DB_POOL_SIZE` and `CHECKPOINT_POOL_SIZE`. Their defaults are today's values.
- **Re-seeding now also clears the saved workflow checkpoints** of the runs it deletes. 676 orphaned threads had built up. Nothing was re-seeded today.
- **Token checks count the response schema and tool declarations**, which are sent with every prompt. Real prompts stay far under the cap (largest 2,665 of 8,000).
- **Fallback-model answers are no longer cached** under the default model's key.
- **The evaluation reviewer name is documented correctly** as `rca-eval`.

Not changed: the response cache still has no expiry. The seed clears it, and the daily quota limits how fast it grows.

### 2026-12-01: Code audit findings 8–12

- **Masking catches more secrets:** AWS and GitHub keys, `sk-proj-` keys, passwords in connection URLs, values after `password=` and similar keys, and short IPv6 addresses. An email written right after `log:` is masked too. The synthetic data masks exactly as before (checked on all 154,064 records), so no re-seed is needed.
- **Rate-limit waits stay inside the deadline.** A wait longer than the time left goes straight to the fallback model.
- **Failed steps keep their traceback** in the API log, with the run ID. The UI shows a domain error's message, but only the type of anything else, so driver text with stored values is not shown.
- **Busy windows are flagged.** When a log tool hits its row cap and drops relevant rows, the run goes to review with "busy window: not every log line was read". Benign noise is dropped first.
- **Tests** for each fix. Still missing: a CI job, and unit tests for the evaluation, ingest and seed code.

Checks: 670 unit tests and Ruff clean; Docker suite 718 passed, 4 skipped. The API and UI were rebuilt and checked live:
- A known incident (INC-2253) gave the right cause, origin and fix steps. A second Analyze click followed the same run.
- An unknown one (INC-2736) paused for review.
- Two simultaneous approvals of the paused run stored one review, with the email in the comment masked. The checkpoint tables hold only the placeholder.

Files changed: `privacy/masking.py`, `llm/gateway.py`, `orchestration/nodes.py`, `orchestration/routing.py`, `tools/log_tools.py`, `schemas/findings.py`, `agents/log_analysis.py`, `agents/correlation.py`; tests in `test_masking.py`, `test_gateway.py`, `test_error_matrix.py`, `test_agents.py`, `test_correlation.py`, `test_routing.py` and the new `integration/test_log_tools_db.py`; DESIGN, AGENTS, ARCHITECTURE, README and SECURITY docs.

### 2026-12-01: Code audit findings 4–7

- **A double click on Submit stores one review.** Reviews are applied one at a time, and an exact repeat of the latest one is skipped. A different later review is still recorded.
- **Repeated Analyze clicks follow the run in progress** for that incident instead of starting more runs and spending the quota again.
- **The run's 180-second deadline starts when a worker picks it up**, not when it is queued, so a run that waited no longer falls back early.
- **The evidence-only report cannot fail on a document lookup.** A failed lookup gives a report without fix steps and a note in the trace.
- **The API refuses foreign `Host` headers** (400), which closes the DNS-rebinding path from a web page to the local API.

Files changed: `services/rca_service.py`, `agents/fallback.py`, `api/main.py`, tests (`test_rca_service.py`, `test_agents.py`, `test_api_fuzz.py`, and the test clients in `test_error_matrix.py` and `integration/test_api.py`), and DESIGN.md, SECURITY.md and README.md. The locks assume one API process, which is how the Dockerfile starts it.

### 2026-12-01: P1 fixes from the code audit

The three must-fix P1 findings in `reports/CODE_AUDIT_2026-12-01.html` are fixed, with your approval:
- **A lost network connection falls back.** The Gemini adapter turns network errors (no connection, DNS failure, reset) into `LLMServerError`, which the gateway retries and the agents fall back on. Before, the raw `httpx` error failed the run.
- **Custom incidents give 422 or 409, not 500.** Masking can make text longer, so the title and symptom are checked again after masking; too long gives a 422 with a plain message. A duplicate ID created by a second request at the same moment gives a 409.
- **Review comments are masked** before they are stored or put into the checkpoint (RULES 9). Comments stored earlier are unchanged.

Files changed: `llm/gemini_client.py`, `services/rca_service.py`, `api/main.py`, two new unit test files (`test_gemini_client.py`, `test_rca_service.py`). No schema, setting or dependency changes.

### 2026-12-01: Fix coverage above the baseline on test

- **Fix coverage is scored on the full step.** It now reads each step's action, where and how, the same text the engineer reads (`eval/scoring.py`, one new test). Before, only the one-line action was read, so correct steps that named the service in `where` counted as misses. On dev, both systems went from 0.69 to 0.96.
- **Committed and re-ran the test split.** The working tree was committed locally (`36b38d5`, not pushed), and the test split ran a second time with your approval: 99 requests.

| Test split | Full system | No-LLM baseline |
|---|---|---|
| Fix coverage, same rule as Day 4 | **0.88** (was 0.57) | 0.83 (was 0.83) |
| Fix coverage, action + where + how | **0.93** | 0.88 |
| Top-1 / origin / abstention | 17/17 · 25/25 · 4/4 | same |
| Sent to review | 10/25 | 25/25 |

The jump from 0.57 to 0.88 comes from showing the model the Resolution section (done 29 Nov), not from the scorer. Still missed: *extend broker volume* (2) and *restore DB_POOL_MAX* (1). EVALUATION.md, README, the manager summary, the demo script and the feature audit quote the new numbers.

### 2026-12-01: Four workflow bugs fixed

The four bugs confirmed in the improvement review are fixed, each with a regression test:
- **Expanded search kept.** When the first knowledge search finds nothing, the second, expanded search now reaches the solution. Before, the graph sent it back through the first search, which overwrote it.
- **Expanded search relevance.** It counts as relevant only on an exact error-code match. The words the expansion adds had lifted a cache-timeout document over the threshold for the two dev unknowns, which then stopped abstaining.
- **Unsupported claims sent to review.** When the verifier asks for a rewrite but the run has no LLM call left, the report now goes to review with confidence capped at 0.4. Before, it finished unreviewed.
- **New review reason: no single origin.** A named cause is sent to review when correlation finds no single origin (pattern unclear or multiple independent).
- **Unknown services skipped.** A latency row from a service outside the taxonomy no longer crashes log analysis.

Checks:
- 676 tests pass, including the 46 integration tests against the running database.
- Ruff check and format are clean.
- The dev evaluation without the model matches the 2026-11-29 run on 14 of 15 incidents. INC-2253's Recall@5 rose from 0.67 to 1.00.

Measured with the model the same day: dev run `eval_dev-20261201T104546Z-llm`.
- 15/15 incidents give the same category and origin as the 29 Nov run, and the two unknowns still abstain.
- The same 6 runs go to review.
- Recall@5 is 0.92 (was 0.91).
- No dev incident triggers the new "no single origin" reason or runs out of calls before a revision, so those two paths are proven by unit tests only.
- The API container was rebuilt with the fixes.

Files changed: `orchestration/graph.py`, `orchestration/nodes.py`, `orchestration/routing.py`, `agents/solution.py`, `agents/knowledge_search.py`, `agents/log_analysis.py`, three unit test files, and the architecture, design, agents, README, test-plan and diagram docs.

### 2026-12-01: Improvement review

New [IMPROVEMENT_REPORT.md](IMPROVEMENT_REPORT.md): a full review of the code, evaluation and docs. It lists every weak spot found, each with its severity, file reference and fix, plus a suggested order of work. Headlines:
- The model does not yet beat the no-LLM baseline, and the evaluation data shares templates with the knowledge base.
- Confidence is the model's own figure, capped downward only.
- The services and categories are a closed set.
- Four workflow bugs were confirmed in the source, the main ones being that the expanded search result is overwritten and that unsupported claims can finish without review when the run is out of LLM calls.
- Reviews can be stored more than once.
- Masking misses several common secret formats.

No code changed.

### 2026-12-01: User guide

New [USER_GUIDE.md](USER_GUIDE.md): how to use the app step by step (start, status, pick or add an incident, analyse, the verdict, each tab, review), with the point to make to an engineer at each step, a short summary of what the assistant is and is not, and what to do when something goes wrong. The labels match the UI code. Linked from the README. No code changed.

### 2026-11-30: README explains how RAG works

New README section, How RAG works: one flow diagram from Markdown to a grounded report, then indexing (parse, chunk, header, mask, embed, store, re-run safely), query building, hybrid search with every setting, the relevance gate and second try, the attached Resolution, what the model sees, the grounding checks and confidence caps, where each part lives, and the measured retrieval quality. Checked against the RAG code and EVALUATION.md. No code changed.

### 2026-11-30: README rewritten

README.md is now a full guide in plain English: what the app does, the input and output (with an example report), how a run works, the high-level and low-level design, the tech stack, and how to set up, run, test and deploy it, plus every environment variable with its default. Seven Mermaid diagrams (run flow, context, containers, search, data model, request sequence). Commands, links, defaults and the example report were checked against the code; the diagrams were not viewed rendered. No code changed.

### 2026-11-30: Six fixes from the code review

- Opening a run no longer fails a run that is only waiting for a worker, and a failed run can't be flipped back to completed by a late finish.
- The no-model report gives one clean step for runbooks with a single step (RB-K8S-01, RB-OBS-01 gave five, three of them empty).
- The page describes only references the run actually showed the model; a made-up log ID stays a bare ID instead of showing an unrelated real line.
- Review reasons and error text in the page's warning and error boxes are escaped, so they can't render links or images (RULES 14).
- "Correct" sends only what the reviewer changed, and refuses a correction that changes nothing.
- A deploy counts as a second possible cause only on a service that itself failed. On the generated data the three ambiguous incidents it flagged are still flagged.

11 new tests. The database held a small dataset, so 3 integration tests failed; it was re-seeded with the medium seed-42 data (40 incidents, 153,854 lines, 52 documents; earlier runs cleared) and they pass, so all 671 pass. Image rebuilt and the API and UI restarted on it: `/health` returns `{"status":"ok","db":true,"llm":true}` and the UI answers. Not yet clicked through in a browser; nothing re-run with the model.

### 2026-11-30: Detailed fix steps, references in words, a new UI

Fix steps now say where, how and how to check each one worked, and name the document they came from. The 14 known issues and 12 runbooks got step-by-step Resolutions to match. Every reference a report cites comes back from the API with what it is, so the page shows "Known issue KI-001 '401 spike after signing key rotation without overlap', Resolution section" instead of `kb:KI-001#c3`. The Streamlit UI was rebuilt as small modules: the ticket, the verdict in plain words, then *What to do*, *How it was found* (one panel per agent: what it checked, what it found), *Evidence* (log lines always include where each service first failed) and *Review*. Checked in a browser, which also caught a crash while a run was in progress and the Review tab losing its place; both fixed. Dev retrieval 0.94 → 0.92; every category, origin and baseline fix score unchanged. 660 tests pass (656 + 4 skipped in Docker); the edge-case audit still passes 71/71. Live check of solution prompt v3 on 5 dev incidents (21 requests): 5/5 right, every fix step filled in with where, how, check and its source document, 21/21 answers valid on the first try. Note: re-seeding empties `app.llm_calls`, so the day's quota counter restarts at 0 even though Google has counted earlier requests (about 11 on 29 November).

### 2026-11-30: Bug fixes and an edge-case audit

Fixed the open bugs from the feature audit, then tested the running system the way a real week would: 71 scripted checks against an API with the model off (`scripts/edge_case_audit.py`) plus database outages and restarts, API restarts and a bad model key by hand. Nine bugs fixed:

- run totals now count failed calls, as the budget does;
- a NUL character in a ticket or comment no longer gives HTTP 500;
- a quiet hour no longer blames a healthy service;
- a correction must say what is correct;
- reports on the external provider cite the lines that blame it;
- a run cut off by a restart is closed instead of staying `running`;
- the first runs after a database restart no longer fail on dead connections;
- the UI says the database is down instead of "run the seed job";
- dates show the year, fix steps lose their stray semicolons, and an oversized upload gets its 413.

TC-04 checked on all 40 incidents: passing. The UI was checked in a browser. The 40 labelled incidents and the dev baseline give the same answers as before. New config `RUN_ORPHAN_GRACE_S=60`. 604 tests pass (600 + 4 skipped in Docker). The audit used no model quota; its 55 `INC-9xxxxx` test tickets and their 97 runs were removed afterwards, keeping the model-request records so today's quota count is unchanged. Details in docs/EDGE_CASE_AUDIT.md.

### 2026-11-30: Documents brought up to date

Went through every document against the current state. README now says the baseline criterion is not met, lists the diagram page, PROGRESS and REVIEW, and warns that `reports/` is git-ignored. PROGRESS: status, open weaknesses, what is waiting on you and the doc status table. TASK: status line, known issues (one claimed a second test run had happened; it hasn't) and next steps. DESIGN and DATA_DICTIONARY: the small dataset's counts were wrong (15,131 lines and 8 changes, not ~15.4 k and 7) and the plain-English wording is described. AGENTS: correlation reads the "call to X" phrase in caller messages. EVALUATION: status line, how to reproduce the retrieval check, and a sentence that said the fix-coverage fix was "re-measured on a second test run" (no such run exists; it was checked on dev). Demo script: INC-2058's last live run listed one alternative, not two, and the results segment now says the baseline ties. No code changed.

### 2026-11-29: Second feature audit

Rewrote docs/FEATURE_AUDIT.md against the end-of-day state. New findings: the evaluation reports EVALUATION.md cites live only in the git-ignored `reports/` folder, and the runs behind them are gone from the database; the model has not yet run on the plain-English log wording; ANALYTICS.md was still a Day 1 outline naming a script that doesn't exist. Fixed the doc items: ANALYTICS.md has its status, the right command and the figures from the recorded runs; the two empty D1.1 research rows are answered; "three models" is two; the cold-start note no longer says it would wipe recorded runs; the status-audit file name is corrected. No code changed.

### 2026-11-29: Plain-English log and error messages

Every message the generator writes now reads as a sentence a person can follow, with the error code kept as it was, e.g. `The payment provider did not respond within 5014 ms` and `Out of memory: the container was killed (OOMKilled, memory limit 1Gi)`. The error-code meanings in `taxonomy.py` and the knowledge-base lines that quote messages were updated to match, and DATA_DICTIONARY.md now lists an example line for every code. Only the `message` field changed: timestamps, codes, trace IDs, labels and the dev/test split are identical. Data regenerated, image rebuilt, database re-seeded (this cleared 3 old analysis runs and 10 cached model answers). Dev retrieval is unchanged (Recall@5 0.94, MRR 1.00), the no-LLM baseline gives the same answers, and the unknown cases moved further below τ. New `tests/unit/test_log_wording.py`; 595 tests pass. The frozen test run used the old wording; no model calls were made.

### 2026-11-29: Sequential runs are closed

`run_sequential` (retrieval check, injection test, `scripts/try_agents.py`) now ends its run `completed`, or `failed` with the reason if an agent raises; the failing step is recorded as `error`. Before, those rows stayed `running` and the API's startup sweep later failed them (25 on the last restart). Two new integration tests; 589 tests pass, and a full run of the suite leaves no run in `running`. The API doesn't use this runner, so it needed no restart.

### 2026-11-29: API and UI restarted on the new image

`docker compose up -d api ui`: both containers recreated from the image built after the code audit; `/health` returns `{"status":"ok","db":true,"llm":true}`, the UI answers, and API logs are JSON lines. On startup the orphan sweep failed 25 runs left `running`: 15 from the retrieval check and 10 from the injection test, all from `run_sequential`, which never closes its runs. No evaluation result was touched (142 finished eval runs intact). Recorded in FEATURE_AUDIT.md as item 12; not fixed yet.

### 2026-11-29: Feature audit

[FEATURE_AUDIT.md](FEATURE_AUDIT.md): every major feature with its state and what is open, a ranked list of what is wrong, and the remaining tasks with who does them. The two items that matter most before a demo: commit the working tree, and restart the API and UI so they run today's code. Also recorded the Docker test run after the code audit: 583 pass, 4 skip (git-history checks need a checkout).

### 2026-11-29: Code audit and clean-up

A pass over every module for dead code, logic that broke a rule, missing docstrings and anything that read as machine-written. No change to any answer: the medium and small datasets regenerate byte-identical, the dev no-LLM baseline gives the same categories, origins, statuses and confidence, and dev retrieval is unchanged (Recall@5 0.94, MRR 1.00).

**Fixed**
- Tool calls raised a bare `RuntimeError` and a non-domain `ToolNotAllowed`; they now raise `ToolError` (RULES 22). The registry's docstring still described the tool round that moved out of it.
- The log tools hard-coded the 120-minute latency baseline while `BASELINE_LOOKBACK_MIN` sat unused in config; they read the setting now.
- Nothing configured logging, so RULES 23 (JSON lines with the run ID) wasn't met; the API now logs that way at `LOG_LEVEL`.
- Error correlation labelled a FATAL span without an error code as "latency"; it is "error" now. Its `run()` took an incident it never used.
- The retriever's loop variable shadowed its own `codes` parameter (worked only because of the order of statements).
- `seed.py` built its `COPY` statement with an f-string; it is a constant now (RULES 7).
- `/health` checked the database by counting model requests; it pings it.
- Four missing type annotations (RULES 19).

**Removed** (nothing used them): four settings, a report field that always repeated the origin, three methods used only by tests, a duplicated citation regex, a duplicated placeholder pattern, an unused generator argument, two stale `noqa` markers.

**Documented**: every module, class and function in `src/` and `scripts/` and every test helper has a one-line docstring saying what goes in, what comes out and any side effect. The schemas sent to Gemini get comments instead, so the prompts stay byte-for-byte the same.

**Checked**: 587 tests pass, including new ones for JSON logging and the tool exceptions; Ruff clean, including the stricter unused-`noqa` check.

### 2026-11-29: Run limits, repair checks, routing and ambiguity review

Code gaps from the status audit (`reports/RCA_POC_Status_and_Gap_Audit-1.html`), fixed after the frozen test run. No change to any category, origin or confidence: the dev no-LLM baseline gives the same answers as before.

**Gateway and budgets**
- The JSON repair prompt is now masked and quarantined (it repeats the model's own answer) and checked for size, the run's token budget and the daily quota. Before, it skipped all four.
- A call that fails after reaching the model is charged to the run: a failed repair used to leave 2 calls uncounted. Retries and the fallback model count once.
- The token budget is checked before sending (input estimate + output allowance), not only between nodes.
- The rate limiter no longer waits past the run deadline.

**Routing and review**
- Specialists start only on their documented triggers; a model suggestion is noted in the reason. The cascade fallback rule checks failure order along dependencies.
- New review trigger, competing evidence: a second change before onset, or errors outside the origin's failure chain. On the recorded runs it flags 4 of 6 ambiguous incidents and nothing else (TC-06 partly passing).

**Evaluation report**
- Schema validity per logical request, the unsupported-claim rate, and a calibration table. For the test run: 98/98 valid first try, 0.00 unsupported claims over 22 checked reports, confidence 0.50 on the 4 abstentions and 0.95 on the 21 named causes, all right.

**Tests**
- New `unit/test_routing.py` (17 tests; TEST_PLAN referred to a routing test file that didn't exist) and `unit/test_budget_limits.py`; 11 more gateway and rate-limiter tests. TEST_PLAN's TC-10–12 file references corrected. 579 tests pass with the Docker database; Ruff clean.

**Checked live afterwards** (dev split, cache off, 61 requests): 11/11 top-1, 15/15 origin, both ambiguous incidents sent to review, p95 10.2 s (TC-25 passes as written), no repairs, no fallback.

**Also on 2026-11-29**
- The docs now say the full system did not beat the no-LLM baseline (spec §8.2): top-1 tied at 17/17, automatic fix coverage 0.57 against 0.83. TASK.md had said every accuracy target was met.
- The demo's cascading example is INC-2058 (an external provider with no logs of its own); INC-2253 is labelled known, not cascading.
- The two ambiguous incidents nothing flags (INC-2470, INC-2825) are a pilot item in TASK.md.

**Not done**
- Nothing committed; the second test run waits for that.

### 2026-11-29: Day 4 (evaluation, security, docs)

**Evaluation harness** (`src/rca/eval/`)
- `rca-eval --split dev|test [--limit N] [--no-llm] [--judge N]`: runs incidents through the same service as the API, scores each run before approving it automatically, writes `eval.results` and `reports/eval_<run>.md` / `.csv` (overall with 95 % intervals and targets, per difficulty, answers per category, failures, unmatched fix actions for a hand check, every incident). Stops early when the daily quota runs low. The test split refuses a dirty tree or a second run without `--allow-rerun`.
- `python -m rca.eval.perf`: latency, model time, rate-limit wait, tokens and per-agent time from recorded runs, with no new model calls.
- LLM judge for a sample (one call each, rubric prompt `judge` v1).

**Results.** Dev: every accuracy target met, nothing to tune. Test (once, frozen at `18de195`): top-1 17/17, top-3 21/21, origin 25/25, abstention 4/4, citation validity 1.00, 98/98 responses valid first time, p50 6.7 s, p95 36.5 s (one run retried two server errors, one got slow responses). The no-LLM baseline scores the same accuracy: on this data the model's measured value is calibration (8 of 25 reviews against 25 of 25) and explanation. Full tables in EVALUATION.md.

**Error analysis, and what changed after the test run**
- Fix coverage 0.57 automatic, 0.74 hand-checked. 10 of the 11 real misses came from Resolution sections that search never returned (ranked by similarity to symptoms, two chunks per document). Knowledge search now attaches the best document's Resolution chunk; solution prompt v2 builds the fix from it. Dev: hand-checked coverage 0.85 → 1.00; the automatic number fell (0.81 → 0.69) because the knowledge base's wording differs from the labels'.
- Alternatives that restated the answer are dropped.
- Open: ambiguous incidents come back at 0.95 without review (TC-06 fails). Needs an ambiguity signal; in the backlog.
- Measured and rejected: a cosine fallback for fix matching (non-matches scored above real paraphrases).
- The LLM judge (4.4 / 4.8) disagreed with a hand check on 3 of 5 cases, in both directions: kept as a sanity check only.

**Security suite** (`tests/security/`)
- Injection: the five incidents with planted lines run through the real agents and gateway (scripted client); lines quarantined, answers unchanged, no planted line, email, card, phone, JWT or bearer token in any prompt.
- API fuzz: nothing invalid reaches the service, 413 for oversize, 200 random bodies never cause a 500. Secrets scan of tracked files (a test) and of the whole git history (checked once by hand).
- SECURITY.md final: threats mapped to the 2025 and 2026 OWASP LLM Top 10 (checked on genai.owasp.org; 2026 renumbers several entries and adds Hidden Context Exposure); checklist ticked.

**Found along the way**
- A security test seemed to show the expand_search prompt lacked the untrusted-data rule; it had it in other words, and the test was too literal.
- A Day 3 doc script had inserted the same rows three times into TEST_PLAN and twice into DESIGN; removed.

**Not done / not verified**
- Cold start from `docker compose down -v` not timed: it would wipe the recorded eval runs.
- Demo rehearsal and backup recording are the owner's.
- The Resolution fix is shown on dev only; the test numbers are those of the frozen commit.

### 2026-11-28: Readability refactor (whole code base)

Every module was reread and rewritten for a new developer to follow: descriptive names instead of one-letter ones and aliases (`S`, `C`, `inp`, `corr`, `rep`), long functions split into named helpers, a docstring on each module and public function, named constants for repeated numbers, no `# fmt: skip`. Behaviour did not change, and that was checked rather than assumed (see "Checked" below).

**Structure**
- `taxonomy.py`: `parse_service`, `parse_category`, `is_benign`, `blamed_dependency`, used by the agents in place of scattered try/except and dictionary lookups.
- The tool round moved from `tools/registry.py` to `agents/tool_round.py`. The registry now only declares, allow-lists and runs tools.
- `services/deps.py`: one `Deps` object with a pool for the repository (`rca_app`) and one for the tools (`rca_agent_ro`). It is a context manager, so scripts and tests close their pools.
- Gateway: each request is one frozen `_Request` object instead of a positional tuple; retry, fallback, repair and recording are separate methods.
- Tools return Pydantic models through `class_row`; the repository returns dicts through `dict_row` with SQL aliases (about 60 lines of key tuples gone).
- Data generator, planner and seed loader split into small, named steps. The random-number call order was kept, so the dataset is byte-identical.
- UI split into functions; categories and services come from `taxonomy.py`; a deprecated Streamlit argument replaced.
- Removed unused code: `FailingSpans.baseline_p95_ms`, the gateway's `describe()`, `config.REPO_ROOT`, a test-only gateway wrapper.

**Faster**
- Masking the medium dataset: 23.3 s → 1.4 s (a pattern runs only when it matches; protected spans are computed once). Seeding: 38 s → 11 s. Masked counts are identical (card 500, email 508, IP 516, JWT 504, phone 529).
- Failing-span lookup: one SQL query fewer per call.

**Found and fixed along the way**
- Two constants had crept into SQL through f-strings in `tools/log_tools.py`; they are parameters now. The static test missed them because it didn't look inside triple-quoted f-strings; it does now.
- Per-line Pydantic validation in the seed loader was too slow for 154 k lines; it moved into a unit test on generated lines.

**Checked**
- Small and medium datasets regenerate byte-identical to the pre-refactor manifests.
- Dev retrieval check unchanged: Recall@5 0.94, MRR 1.00, origin 15/15, baseline 15/15; cosine range unchanged.
- 457 tests pass (unit, integration against the Docker DB, security); Ruff check and format clean.
- `scripts/try_agents.py --no-llm` and one live UI run through the API (BAD_CONFIG_DEPLOY / order-service for INC-2702).

**Not verified**
- The UI has still not been looked at in a real browser.
- Only one live LLM run after the refactor (to save quota); the prompts are byte-for-byte the same, so cached answers still apply.

### 2026-11-28: Day 3 finished

**Error matrix**
- Every row of DESIGN §6 now has a test: `tests/unit/test_error_matrix.py` (17 cases) and `tests/integration/test_error_matrix_db.py` (restart sweep). The file's docstring says which other files cover the remaining rows.
- Two rows didn't match the code. A window still empty after widening could get a category from a KB match on the ticket title alone; it now returns UNKNOWN "insufficient data" without calling the model. "Database down: 3 retries, then 503" was never built, and a request waited 30 s for a pooled connection; every pool now waits at most `DB_WAIT_S` (5 s) and the design says what actually happens.

**Docker**
- Compose services `api` (healthcheck, its own passwords, the Gemini key, port 8000 on localhost), `ui` (only `API_BASE_URL`, port 8501 on localhost) and `test` (a `test` stage of the same image with pytest and Ruff; tests, scripts and config mounted read-only; DB passwords but no Gemini key). Checked inside the containers: the UI has no secrets, the API runs as uid 10001 without the owner or eval passwords.
- `docker compose --profile test run --rm test`: 476 passed in 14 s.

**UI, checked in a browser** (against the Docker stack)
- Analysis, report, trace, evidence and the review form all work, and untrusted text shows as plain text. Fixed what the page showed:
  - A run paused for review read "0.0 s · 0 LLM calls": totals were only written when a run finished. They're now written on pause too, and latency keeps that first value, so it measures the analysis rather than the reviewer.
  - "Review (required)" didn't say why. The API now returns the pending review reasons from the paused graph, and the page shows them ("Why: SEV1 incident").
  - The call count includes cache hits by design (ANALYTICS); the page now says how many ("4 LLM calls (4 from cache)").
  - "why it ran" was cut off at the right of the trace table; it now sits next to the agent. Streamlit's Deploy button is hidden.
- The evidence panel showed the KB query using a "retry succeeded" line as the origin's sample message. It now uses the message behind the origin's error code; dev Recall@5 and MRR are unchanged and known-issue cosine went up (INC-2702: 0.804 → 0.866).

**Live, 5 dev incidents** (one per difficulty, through the Docker API)
- 5/5 categories right; the unknown case answered UNKNOWN at 0.50 and waits for review. No fallback model, no deterministic report, no step errors. Details in EVALUATION.md.
- Runs took 6–25 s. About 12 s of each later run is the token bucket pacing back-to-back runs at 12 requests a minute; the model's own time was 6–12 s.
- The ambiguous case came back at 0.95 confidence: worth watching for calibration on Day 4.
- Quota used today: 27 requests of the 450 allowed (90 % of RPD), all on the default model.

**Not verified**
- Cold start from `docker compose down -v` to a working UI (target under 10 minutes) wasn't timed; it would wipe today's runs.
- The host test suite was slow today (75–150 s against 15 s earlier) because the machine was busy: loading the embedding model alone varied from 5 to 26 s. Inside Docker it ran in 14 s.

### 2026-11-28: Day 3 (earlier in the day)

**Done and tested**
- Gemini key verified: `gemini-3.5-flash-lite` and the fallback `gemini-3.1-flash-lite` work; structured output and manual function calling work; tools + schema in one call is accepted. `gemini-3.8-flash` returned 503 (high demand); it's optional.
- LangGraph workflow (`orchestration/graph.py`, `nodes.py`, `routing.py`, `budget.py`) with the Postgres checkpointer in the `orchestration` schema; parallel specialists; interrupt/resume for review.
- Cascade and change analysers, expand_search (LLM rewrite or deterministic), and a verifier with a **grounding rule**: a category stands only if a retrieved KB document has it. A live run had shown the model answering CACHE_TIMEOUT for the hidden deadlock case; it now becomes UNKNOWN and goes to review.
- Service layer and FastAPI (`/health`, `/incidents`, `/analyze`, `/runs/{id}`, `/runs/{id}/review`, `/runs/{id}/evidence`, `/quota`), with a 64 KB body limit and 404/409/413/422/503 error mapping.
- Live graph runs: the DB-pool cascade gives DB_POOL_EXHAUSTION / payment-service with both specialists (4 calls, 4.2 s); the hidden deadlock gives UNKNOWN / inventory-service, review, approve, completed.
- Fixed along the way: the verifier couldn't see change events (false "unsupported" claim); regeneration repeated the identical prompt (cache hit, no-op); a NULL fallback flag on runs with no LLM calls.


### 2026-11-28: Day 2 build

**Knowledge base and retrieval**
- `rag/chunking.py`, `rag/embedder.py` (FastEmbed, query vs passage embeddings), `rag/ingest.py` (idempotent by content hash), wired into `rca-seed`: 52 docs → 190 chunks; a second run writes nothing.
- `rag/retriever.py`: one SQL statement fusing vector similarity, OR-joined full-text search and an exact error-code boost (RRF), at most 2 chunks per document, plus a small bonus so known issues outrank postmortems that share a code.
- The embedding model is now baked into the Docker image; the containerised seed job ingests the KB with no download.

**LLM gateway** (`llm/`)
- Gemini adapter (the only module importing the SDK), token bucket and Pacific-day quota, Postgres response cache, retries with backoff inside the run deadline, fallback model, schema validation with one repair call, and a record of every request in `app.llm_calls`.

**Tools** (`tools/`)
- Read-only tools for logs, traces, failing spans, the service graph, changes and the KB, each with a validated argument model. A per-agent allow-list. A manual tool round (the model asks, code checks and runs up to 3 calls), every call recorded, refusals included.

**Agents** (`agents/`)
- Log Analysis, Error Correlation, Knowledge Search, Solution, and the deterministic report, which doubles as the no-LLM baseline. Prompts v1 in `llm/prompts/`. `orchestration/sequential.py` runs them in order (also the plain-Python fallback for the graph). `scripts/try_agents.py` shows what each produced.

**Measured (dev split, no LLM)**
- Origin found in 15/15 incidents, including a cache with no errors of its own, OOM-killed pods, an external provider with no logs, and a hung worker pool.
- Recall@5 0.94, MRR 1.00. The no-LLM baseline gets the category right 15/15.

**Found and fixed along the way**
- τ had to rise from 0.70 to 0.80. At 0.70 the hidden "deadlock" incidents passed on cosine (0.742) and got a wrong category; all known cases match on exact error codes, so cosine is now trusted only above that. Tuned on dev only.
- The appendix's FastEmbed setting `FASTEMBED_CACHE` is the wrong name (it's `FASTEMBED_CACHE_PATH`); we pass the cache folder explicitly.
- KB titles with colons broke YAML front-matter; titles are now quoted.
- The external-provider incident first came out UNKNOWN (the wrong code was picked to stand for an origin that can't log); fixed by using the code that blames it.
- The fix-step splitter cut "back to 50. 2. Restart" in the wrong place; caught by a unit test.
- The gateway kept per-call state on the shared object (a race under concurrent runs); each attempt's record now travels with its response.
- Three spots built SQL with f-strings (one an int-cast `SET LOCAL`); all removed, and a static test now enforces RULES 7.
- Removed every `# fmt: skip` marker so the code follows one formatter style.

**Not done / not verified**
- No live Gemini call yet: needs your key. The gateway is tested with scripted fakes only.
- The tool round + summary flow (2 calls) is designed to work whether or not the model accepts tools and a schema together; the smoke script will confirm.
- On this clean synthetic data the no-LLM baseline is already strong (15/15 on dev). The LLM's added value will have to show on the test split's harder cases; the Day 4 report will say so either way.

### 2026-11-28: Day 1 build

**Repo and docs**
- Git repo on `main` with `.gitignore`, `.gitattributes` (LF for scripts and SQL, so they run in Linux containers), `.dockerignore`.
- Wrote ARCHITECTURE, DESIGN, REQUIREMENTS, RULES, AGENTS (with the corrected AI context block), CLAUDE, TASK (decisions log seeded from the review), DATA_DICTIONARY, SECURITY, TEST_PLAN, EVALUATION, ANALYTICS, README. Every review fix is written into the design rather than listed separately.

**Project**
- `pyproject.toml` (Python 3.12 via uv, Ruff, pytest), `config/rca.env` (all tunables, committed), `.env.example` (secrets only), `src/rca/config.py` (settings, secrets via `require()`), `taxonomy.py` (categories, 10 services with dependency graph and owners, 25 error codes), contracts in `schemas/`.
- `.env` created locally with random DB passwords; Gemini key left for you.

**Database**
- `docker-compose.yml` (db on 127.0.0.1:5433; seed profile), `db/init/00–03` (roles from env vars, pgvector, 15 tables in `app`/`kb`/`eval`/`orchestration`, least-privilege grants), `docker/app.Dockerfile` (one image, non-root), `db/pool.py`.
- Schema additions over the spec: `app.llm_calls` (per-request records, replaces the daily-usage table), run mode / thinking tokens / rate-limit wait / fallback flags on runs, `split` on ground truth, `dataset_tag` hidden by a column grant, `search_path` so the checkpointer creates its tables in `orchestration`.

**Data**
- Generator (`rca-gen`): trace-based traffic for 9 services, 12 scenarios plus 2 hidden ones, cascades with real timeouts, clock skew, missing trace IDs, red-herring changes, fake PII, 5 injection lines, 40 tickets, stratified dev/test labels, 52 KB documents, manifest with hashes.
- Loader (`rca-seed`): masks everything at ingestion and bulk-loads; the seed container now generates and loads inside Docker, so a fresh clone needs no data files.
- Masking rewritten from the appendix version after testing it (stable keyed placeholders; no damage to versions, IDs or timestamps).

**Found and fixed along the way**
- Ruff's Markdown formatting rewrote three verbatim spec files; restored them byte-for-byte from git and excluded `docs/` from Ruff.
- 5 small-scale incidents didn't fit in 6 h; small scale is now 10 h.
- The first scenario mix was lumpy (one scenario 7 times, another once); rebalanced so all 12 known scenarios appear.
- `rca_app` needed `public` on its search path for pgvector's type, alongside `orchestration` for the checkpointer.

**Verified**
- 166 tests pass. The grant matrix was checked against the real database; there's no raw PII in the 154k loaded rows; the dataset hashes identically across processes; the Docker seed job reproduces the host counts exactly.
- From the installed SDK: `thinking_level` is an enum, the timeout is in ms, and the usage and error type names are recorded in TASK.md.

**Not done / not verified**
- D1.1: the model IDs, quota, billing state and "tools + schema in one call" need your key.
- `FakeLLMGateway` moves to Day 2 together with the gateway port it fakes.

### 2026-11-28: spec intake
- Saved source doc 12 (§10 appendix code) and reviewed it: 9 findings (R104–R112). I **ran the appendix masking code** against sample lines and confirmed six bugs: inconsistent and colliding placeholders, a swallowed space after card numbers, version numbers masked as IPs, 10-digit IDs (even inside `log:` citations) masked as phones, and ~10 % of long numbers masked as cards. Other findings: the LangGraph checkpointer needs `search_path = orchestration` for `rca_app`; `FASTEMBED_CACHE` is probably the wrong env-var name; the fresh-clone quick start has no data to seed (the seed container should generate it) and `down -v` wipes the model volume; tunables in `.env` never reach the containers; `set -u` in 00_roles.sh can break DB init.
- Saved source doc 11 (§9 Research and references) and reviewed it: 3 findings (R101–R103). Day 1 research becomes a checklist that answers this review's open "verify first" questions, split between you (account checks) and me (docs and package source). Check OWASP numbering before finalising SECURITY.md. RAGAS, Presidio and ADK stay references, not new dependencies.
- Saved source doc 10 (§8 Testing and evaluation) and reviewed it: 10 findings (R91–R100). The biggest: a per-call `app.llm_calls` table is needed for schema-validity, fallback and latency metrics, and it replaces the separate quota-counter table (R39); test groups are small (≈ 4 unknowns in test, so 60 % means 3/4); TC-04 expects a change report that may not exist; the UI must not render untrusted text as Markdown; the baseline and fallback report become one code path; ₹0 needs a project with no billing account.
- §8.1 answers the strict vs. lenient top-1 question (R85): strict, over known + noisy + cascading. No decision needed from you.
- Status: design intake complete; the readiness checklist and what "start" kicks off are at the top of this file.
- Saved source doc 09 (§7 Four-day roadmap) and its overview image, and reviewed it: 9 findings (R82–R90). The biggest: the shared context block repeats points this review corrected, so a corrected block goes into AGENTS.md; six AI prompts (Day 1A–3B) are missing; "pytest inside the api container" conflicts with .dockerignore (add a test profile); strict vs. lenient top-1 needs your decision; Day 1's generator task is the most overloaded; the single test run should happen after the 13:30 IST quota reset. R3 and R33 are now resolved.
- Saved source doc 08 (§6 Project documentation) and reviewed it: 11 findings (R71–R81). The biggest: RULES.md repeats the layer conflict and the one-field rule can't hold; the AGENTS.md catalogue gives Log Analysis 1 call instead of 1–2; `DB_HOST=db` breaks every host-side command; loading the whole `.env` into every container leaks secrets; the 90 % quota margin gets applied twice; `.env.example` is missing about 15 settings; SECURITY.md should add LLM09 Misinformation.
- Planned docs table now matches §6 exactly. TASK.md holds the single dated decisions log (DESIGN.md no longer has one). Added CLAUDE.md and .gitattributes.
- Saved source doc 07 (§5 Engineering and quality standards) and reviewed it: 13 findings (R58–R70). The biggest: retries can outlast the 180 s run limit (needs a run deadline), runs orphaned by a restart stay "running" forever, the 25 k per-run token cap conflicts with 5 × 8 k prompts, the fuzz test would wrongly reject apostrophes in incident text, FastAPI has no built-in body-size limit, and masking could mangle our own citation IDs. R41 is now resolved.
- Decided the split between TASK.md (day-by-day checklist + prompt-change log, as doc 07 says) and docs/PROGRESS.md (this summary for you).
- Saved source docs 05 (§3 System design, 5 figures) and 06 (§4 Synthetic data, topology transcribed as Mermaid because the image wasn't saved to disk).
- Re-checked findings R1–R34 against these docs. 17 are now resolved or partly resolved; the status table is at the top of REVIEW.md.
- Reviewed doc 05: 14 findings (R35–R48). The biggest: the layer rule is broken by its own design (schemas need a contracts layer 0), no budget is reserved for Solution and Verifier, full-text search requires every word to match, τ = 0.55 is too low for bge-small, and the daily quota counter has no table.
- Reviewed doc 06: 9 findings (R49–R57). The biggest: IST vs UTC mix-up in the sample incident, 40 incidents don't fit in 48 simulated hours, U2's origin can't be found from errors alone, set ordering breaks determinism, and dataset_tag can leak which lines are the fault.
- Changed the planned docs to match the §3.11 layout (project docs at the repo root), keeping ANALYTICS.md and this log.
- Saved source doc 04 (§2 Technology stack) plus its diagram, and reviewed it: 12 findings (R23–R34). The biggest: a revised LLM call budget that adds up to 5 (replaces R15), keeping LLM response schemas flat, two DB roles (read-only for tools), exact matching of error codes alongside full-text, the daily quota counter keyed to Pacific time, and polling for UI progress.
- Saved source doc 03 (§1 Business and technical understanding) and reviewed it: 11 more findings (R12–R22). The biggest: the top-3 target needs ranked hypotheses in the report, confidence should be computed in code rather than taken from the LLM, and a draft per-agent LLM call budget that fits in 5.
- Saved source doc 02 (Start here) and wrote its review: 11 findings in REVIEW.md. The biggest: the 7 agents don't fit the 5-call LLM budget, and the daily quota allows only ~2 full eval runs.
- Added SECURITY.md, AGENTS.md and RULES.md to the planned docs.
- Created `docs/` folder, saved source doc 01, started this progress log.
