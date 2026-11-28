# Progress log

Single place to see where the project stands. Newest entries on top.

## Status

**Phase:** Day 3 (Integration) done. The whole stack runs in Docker Compose (db, seed, api, ui, test), every row of the error matrix has a test, and 5 dev incidents run live came back right. Next: Day 4 (evaluation harness, tuning on dev, the single test run, security suite, demo).

| Area | State |
|---|---|
| Design docs | ARCHITECTURE, DESIGN, REQUIREMENTS, RULES, AGENTS (every agent specified), DATA_DICTIONARY; EVALUATION has its first measured results |
| Database | Postgres 18.7 + pgvector 0.8.7, 4 schemas, 4 roles, grant matrix tested; pooled connections for the app and the tools |
| Data | 72-hour dataset (153,854 log lines, 40 incidents, 67 changes); KB of 52 docs → 190 embedded chunks; seeding takes about 11 s |
| Retrieval (dev, no LLM) | Recall@5 0.94 · MRR 1.00 · origin 15/15 · no-LLM baseline category 15/15 |
| LLM gateway | runs live on `gemini-3.5-flash-lite`, fallback `gemini-3.1-flash-lite` |
| Agents and graph | all agents, LangGraph workflow with checkpointer, interrupt/resume review |
| API and UI | FastAPI with error mapping and body limit; Streamlit UI checked in a browser against the Docker stack |
| Docker | `db`, `seed`, `api`, `ui`, `test`; each container gets only its own secrets |
| Live smoke (dev, 5 incidents) | 5/5 categories; the unknown case abstained and went to review; 6–25 s per run, about half of it rate-limit pacing |
| Tests | 476 passing on the host and in Docker; Ruff clean |

### Waiting on you (D1.1)
Confirm on AI Studio the RPM / RPD for the two models and that the project has no billing account. Everything else in D1.1 is done.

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
| [ARCHITECTURE.md](../ARCHITECTURE.md) | v1 | **architecture** |
| [DESIGN.md](../DESIGN.md) | v1 | detailed design |
| [REQUIREMENTS.md](../REQUIREMENTS.md) | v1 | requirements |
| [RULES.md](../RULES.md) · [AGENTS.md](../AGENTS.md) · [CLAUDE.md](../CLAUDE.md) | v1 (agent specs filled in on Day 2–3) | rules for anyone changing the code |
| [DATA_DICTIONARY.md](../DATA_DICTIONARY.md) | v1 | data |
| [TASK.md](../TASK.md) | live | task board + decisions log |
| [TEST_PLAN.md](../TEST_PLAN.md) | Day 1 inventory | **testing** |
| [EVALUATION.md](../EVALUATION.md) | metrics defined; results Day 2/4 | evaluation |
| [ANALYTICS.md](../ANALYTICS.md) | metrics defined; figures Day 3/4 | **analytics** |
| [SECURITY.md](../SECURITY.md) | outline; final Day 4 | security |
| [README.md](../README.md) | quick start | front door |
| docs/PROGRESS.md | live | **progress** |

## Change log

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
