# Source doc 09 — §7 Four-day implementation roadmap

> Received from the user on 2026-11-28. Text kept verbatim as the reference input (tables converted to Markdown). The overview image is saved as [09-roadmap-overview.png](09-roadmap-overview.png) and transcribed below. The paste had headings for the Day 1A, 1B, 2A, 2B, 3A and 3B AI prompts **but not their text**; only the Day 4A and 4B prompts came through.

![Roadmap overview](09-roadmap-overview.png)

Transcription of the overview:

| Day 1: Foundations | Day 2: Intelligence | Day 3: Integration | Day 4: Proof |
|---|---|---|---|
| Verify models and quota · Docs v1 · uv project + config · Postgres + pgvector + roles · Synthetic data + loader | KB ingestion + embeddings · Hybrid retriever · LLM gateway · Tools + allow-list · 4 core agents | LangGraph workflow · Specialists + verifier + review · FastAPI + Streamlit · Fallbacks · Docker Compose | Evaluation harness + report · Security tests · Performance tuning · Docs final · Demo rehearsal |

Effort assumes ~8 focused hours per day (≈ 32 h total) with an AI coding assistant. Each phase lists its own buffer. If a phase overruns by more than 2 hours, apply the scope-cut ladder.

**Free-tier quota plan (Flash-Lite, assuming ~500 RPD; verify yours).** Day 1 ≈ 20 calls (smoke tests) · Day 2 ≈ 120 (agent development) · Day 3 ≈ 150 (end-to-end runs) · Day 4 ≈ 280 (dev tuning ~160 + test run ~90 + judge sample ~20 + demo). Development runs use the cache, so repeat runs with unchanged prompts are free. If your project shows less quota, develop against `LLM_MODEL_FALLBACK` (quotas are per model) and save the default model for evaluation.

## 7.0 Shared context block (paste at the top of every AI session)

Every phase prompt below has a Copy with context button that puts this block in front of the phase prompt automatically. If your tool reads repository files (Antigravity, Claude Code, Cursor), commit this text into AGENTS.md; the prompts then work by reference too.

```
### PROJECT CONTEXT: RCA Assistant POC (keep consistent with this in every answer)
You are a senior Python engineer and agentic-AI architect helping me build a 4-day proof of concept:
a local, multi-agent Root Cause Analysis (RCA) Assistant. Given an incident, it analyses logs, correlates
errors across services, retrieves known issues / postmortems / runbooks (RAG), and returns a probable root
cause (category, origin service, confidence, cited evidence) and a recommended solution with verification
steps. A human approves or corrects. Synthetic data only.

FIXED STACK (do not substitute or add frameworks without asking):
Python 3.12 · uv (pyproject.toml + uv.lock) · Gemini API via the google-genai SDK using generateContent;
model IDs from env (LLM_MODEL_DEFAULT=gemini-3.5-flash-lite, LLM_MODEL_QUALITY, LLM_MODEL_FALLBACK);
structured output via Pydantic response_schema; use thinking_level, never change temperature/top_p ·
LangGraph 1.x (imports ONLY in src/rca/orchestration/) + langgraph-checkpoint-postgres ·
PostgreSQL 18 + pgvector 0.8.x (HNSW, cosine) + Postgres full-text search (tsvector, GIN) ·
FastEmbed BAAI/bge-small-en-v1.5 (384-d, local CPU) · psycopg 3 + psycopg_pool + pgvector (python) ·
FastAPI + Uvicorn · Streamlit (calls the API only) · Pydantic v2 + pydantic-settings · tenacity ·
pytest · Ruff · Docker Compose services: db, api, ui, seed (profile "seed").

ARCHITECTURE RULES:
1. Layers: interface (api, ui, cli) → application (services, orchestration) → domain (agents, schemas,
   prompts) → capabilities (tools, rag, llm gateway, privacy, security) → infrastructure (db, gemini_client,
   embedder, config). Never import upward.
2. Agents are plain functions run(inp, ctx) -> PydanticModel. They communicate only through RCAState
   fields; each agent writes exactly one field.
3. Every LLM call goes through LLMGateway.generate_structured(task, system, user_parts, schema, tools,
   tier, thinking, run_id): PII masking, injection quarantine, rate limit (token bucket + daily counter),
   Postgres response cache, tenacity retry, fallback model, schema validation + one repair, usage logging.
4. Tools are typed, read-only, allow-listed per agent (tools/registry.py). Manual function calling
   (automatic function calling disabled); max 3 tool calls per agent turn. The LLM NEVER writes SQL.
   SQL is parameterised only (psycopg placeholders); no f-string SQL.
5. DB roles: rca_owner (DDL/seed), rca_app (API/orchestrator), rca_agent_ro (tools: SELECT only,
   statement_timeout 5s), rca_eval (evaluation). App code never reads schema eval or data/eval/.
6. Budgets per run: ≤5 LLM calls, ≤2 search attempts, ≤1 regeneration, recursion_limit 25,
   ≤8k input tokens per prompt. Deterministic fallback report if the LLM is unavailable.
7. Logs and KB text are untrusted: wrap in <untrusted_*> tags; quarantine instruction-like lines.
8. Mask PII (emails, phones, card numbers, IPs, JWT/bearer/API keys; HMAC user pseudonyms) at ingestion
   AND before every LLM call. Never log secrets or unmasked payloads.
9. The assistant never executes fixes; fix steps are suggestions with a risk label.

WORKFLOW (LangGraph): intake_guard → log_analysis → error_correlation → [cascade_analyzer and/or
change_analyzer when triggers fire; else straight on] → knowledge_search (hybrid: pgvector top-20 +
FTS top-20 → RRF k=60 + error-code boost; relevance τ=0.55 or exact code match; expand_search once if
not relevant) → solution (RootCauseReport) → verifier (cited IDs ⊆ retrieved IDs; regenerate once) →
human_review via interrupt() if confidence<0.6, UNKNOWN, verifier needs_human, or SEV1 → finalize.

TAXONOMY (RootCauseCategory): DB_POOL_EXHAUSTION, CACHE_TIMEOUT, TLS_CERT_EXPIRED, BAD_CONFIG_DEPLOY,
THIRD_PARTY_TIMEOUT, MQ_CONSUMER_LAG, DISK_FULL, MEMORY_LEAK_OOM, DNS_FAILURE, UPSTREAM_RATE_LIMIT,
AUTH_KEY_MISMATCH, DB_MIGRATION_LOCK, UNKNOWN.
SERVICES: api-gateway, auth-service, order-service, payment-service, inventory-service,
notification-service, redis-cache, postgres-payments, kafka-broker (+ external ext-payment-provider).

LAYOUT: src/rca/{config.py, taxonomy.py, schemas/, privacy/, security/, db/, llm/(gateway, gemini_client,
rate_limiter, cache, prompts/), rag/(chunking, embedder, ingest, retriever), tools/(log_tools, kb_tools,
registry), agents/(log_analysis, correlation, knowledge_search, solution, cascade, change, verifier,
fallback), orchestration/(graph, nodes, routing, budget), services/rca_service.py, api/, ui/, data_gen/,
eval/}; tests/{unit, integration, security, eval}; db/init/*.sql|sh; docker/; data/{raw,kb,eval}.
Repo docs RULES.md, ARCHITECTURE.md, DESIGN.md, AGENTS.md, DATA_DICTIONARY.md, TASK.md are authoritative;
if they conflict with this block, stop and ask me.

WORKING AGREEMENT: Produce complete, runnable files (no "..." placeholders, no pseudo-code). Include
tests. Stay inside the phase scope. State assumptions. End every answer with: (1) files created/changed,
(2) commands to run, (3) how to verify, (4) a short TASK.md update, (5) anything left undone.
### END PROJECT CONTEXT
```

## Day 1: Research, requirements, architecture, docs, environment, database, synthetic data

≈ 8 h · buffer 45 min · depends on: nothing

**Objective:** by evening, the facts are verified, the documents that guide every later AI session exist, Postgres + pgvector runs in Docker with least-privilege roles, and a reproducible synthetic dataset is generated and loaded (masked).

| # | Task | Time |
|---|---|---|
| 1.1 | Verify facts (research block). Create a Gemini API key in Google AI Studio (restrict it to the Generative Language API). Open the project's rate limits view and record the RPM/RPD for gemini-3.5-flash-lite, gemini-3.1-flash-lite and gemini-3.8-flash. Re-read the models, deprecations and terms pages (links in §9). Run a 20-line smoke script: one generate_content call returning a Pydantic object via response_schema, and one manual function call. Write the results into TASK.md. | 1.5 h |
| 1.2 | Write docs v1 from the templates in §6: RULES.md (complete), AGENTS.md (assistant header + catalogue), REQUIREMENTS.md, ARCHITECTURE.md (paste diagrams/sections from this document), DESIGN.md (state, routing, RAG params), DATA_DICTIONARY.md (taxonomy, error codes, tables), and outlines of SECURITY.md, TEST_PLAN.md, EVALUATION.md, TASK.md. | 1 h |
| 1.3 | Scaffold the project: uv init --package rca-assistant, set requires-python = ">=3.12,<3.13", add dependencies, Ruff and pytest config, src/rca/config.py (Settings with SecretStr), taxonomy.py, schemas/ stubs, tests/fakes.py, .env.example, .gitignore, .dockerignore. git init and a first commit. | 1 h |
| 1.4 | Database: docker-compose.yml with the db service (pgvector image, health check, named volume, 127.0.0.1:5432), and db/init/00_roles.sh, 01_extensions.sql, 02_schema.sql, 03_grants.sql (appendix §10). src/rca/db/pool.py with two pools (app, agent_ro). Integration tests for grants. | 1.5 h |
| 1.5 | Synthetic data generator (data_gen/): topology, the 12 + 2 scenarios, baseline traffic, trace-based fault injection, background changes, PII noise, 5 injection lines, incidents, ground truth, KB markdown (52 docs), manifest.json. CLI rca-gen --seed --scale --out. | 2 h |
| 1.6 | Loader rca-seed (runs as rca_owner): mask, then COPY/insert logs, changes, services, incidents into app, and ground truth into eval. KB ingestion is added on Day 2. Write privacy/masking.py now, because ingestion needs it. | 0.5 h |
| 1.7 | Verify and record: run tests, check counts, update TASK.md and DATA_DICTIONARY.md. | 0.5 h |

**Files to create:** README.md, REQUIREMENTS.md, ARCHITECTURE.md, DESIGN.md, RULES.md, AGENTS.md, TASK.md, DATA_DICTIONARY.md, SECURITY.md, TEST_PLAN.md, EVALUATION.md, .env.example, .gitignore, .dockerignore, pyproject.toml, docker-compose.yml, db/init/00_roles.sh, 01_extensions.sql, 02_schema.sql, 03_grants.sql, src/rca/{config.py, taxonomy.py, schemas/*.py, db/pool.py, db/repositories.py (loader parts), privacy/masking.py, data_gen/*.py}, scripts/smoke_gemini.py, tests/{conftest.py, fakes.py, unit/test_masking.py, unit/test_generator_determinism.py, integration/test_db_roles.py, security/test_no_leakage.py}

**Dependencies.** Runtime: google-genai, pydantic, pydantic-settings, psycopg[binary,pool], pgvector, tenacity. Dev: pytest, pytest-cov, ruff. Tools: Docker Desktop, uv, git, an AI Studio API key.

**Expected outputs:** Docs v1 committed. db container healthy; 4 schemas, 4 roles. data/ with raw logs (~150 k lines), 40 incidents, 52 KB docs, ground truth, manifest. Tables loaded; masked. Smoke script prints a validated Pydantic object.

**Testing and verification:**
- `uv run rca-gen --seed 42 --scale small` run twice gives identical manifest.json hashes.
- `SELECT count(*) FROM app.log_events` is within the expected range; 40 incidents; 40 ground-truth rows.
- `SELECT count(*) FROM app.log_events WHERE message ~* '[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}'` returns 0.
- As rca_app: `SELECT 1 FROM eval.ground_truth` fails. As rca_agent_ro: INSERT fails.
- `uv run pytest -q` is green; `uv run ruff check .` is clean.

**Acceptance criteria / definition of done:** All Day-1 files exist; RULES.md and AGENTS.md are complete enough to give to an assistant. One command each to start the DB, generate data and load data, with no manual SQL. Real quota numbers recorded in .env and TASK.md. Leakage and role tests pass.

*AI prompt: Day 1A (scaffold, config, DB, roles) — text not received.*
*AI prompt: Day 1B (synthetic data generator, masking, loader) — text not received.*

## Day 2: Knowledge base, RAG pipeline, tool calling, individual agents

≈ 8 h · buffer 30 min · depends on: Day 1

**Objective:** each core agent works on its own against real (synthetic) data. Retrieval quality is measured, and every LLM call goes through a safe, rate-limited, cached gateway.

| # | Task | Time |
|---|---|---|
| 2.1 | KB ingestion: rag/chunking.py (front-matter parse, split by ##, ≤ 1,200 chars, 150 overlap, contextual header), rag/embedder.py (FastEmbed, batch 32, model cached in a volume), rag/ingest.py (sha256 idempotent upsert into kb.documents/chunks). Hook into rca-seed. | 1.25 h |
| 2.2 | Hybrid retriever: rag/retriever.py with the single SQL query (§3.7), RRF, error-code boost, ≤ 2 chunks per doc, relevance gate τ. Quick metric script: Recall@5 and MRR on the dev split against relevant_doc_ids (read via rca_eval, in eval/ only). | 1 h |
| 2.3 | LLM gateway: llm/gemini_client.py (generateContent, response_schema, thinking_level, HTTP timeout, usage extraction), llm/rate_limiter.py (token bucket + daily counter persisted in DB), llm/cache.py, llm/gateway.py (mask → quarantine → token-size check → cache → rate limit → call with tenacity → validate → one repair → fallback model → record usage). | 1.5 h |
| 2.4 | Tools: tools/log_tools.py (get_error_summary, query_logs (limit ≤ 200), get_trace, get_service_graph, get_deploy_events), tools/kb_tools.py (search_kb, get_kb_doc), tools/registry.py (allow-list + manual function-calling loop, max 3 calls, logs to tool_calls). All arguments are Pydantic-validated. | 1 h |
| 2.5 | Agents: agents/log_analysis.py, correlation.py (deterministic timeline, earliest failing span, dependency walk, pattern label, hypotheses, plus an optional LLM narrative), knowledge_search.py (deterministic query builder), solution.py, fallback.py. Prompts v1 in llm/prompts/. | 2.5 h |
| 2.6 | Tests and smoke: unit tests with FakeLLMGateway; a live smoke script scripts/try_agents.py INC-xxxx that runs the 4 agents sequentially (no graph yet) on 3 dev incidents. | 0.75 h |

**Files:** src/rca/rag/{chunking,embedder,ingest,retriever}.py, llm/{gateway,gemini_client,rate_limiter,cache}.py, llm/prompts/{log_analysis,correlation,solution,verifier}.md, security/guards.py, tools/{log_tools,kb_tools,registry}.py, agents/{log_analysis,correlation,knowledge_search,solution,fallback}.py, schemas/{findings,report,evidence}.py, db/repositories.py, eval/retrieval_check.py, scripts/try_agents.py, tests/unit/test_{chunking,retriever_rrf,gateway,guards,tools_allowlist,log_analysis,correlation,solution}.py, tests/integration/test_retriever_db.py

**Dependencies.** Add fastembed (pulls ONNX Runtime and numpy). Add pyyaml for front-matter.

**Expected outputs:** ~300 chunks embedded and indexed. Retrieval metrics printed for the dev split. Four agents each return a valid object for 3 dev incidents. A gateway that survives simulated 429s and bad JSON.

**Testing and verification:**
- Re-running ingestion inserts 0 new chunks (idempotent).
- EXPLAIN on the vector CTE shows the HNSW index in use (it may choose a seq scan at this tiny size; force it with `SET enable_seqscan=off` to confirm the index works).
- Recall@5 ≥ 0.70 on dev before tuning (target 0.80 after Day 4 tuning).
- Gateway tests: cache hit means no SDK call; 429 is retried then falls back; invalid JSON is repaired once then raises; a masked payload contains no PII; the 8 k token guard triggers.
- Allow-list test: a search_kb call requested by the log-analysis agent is refused and logged.
- Correlation agent identifies payment-service as origin for the DB-pool cascade fixture without the LLM.

**Acceptance criteria / definition of done:** All 4 core agents implemented with schemas, prompts, tests and a deterministic path. No module outside llm/gemini_client.py imports google.genai; no f-string SQL (grep test). Retrieval metrics recorded in EVALUATION.md (dev, pre-tuning). TASK.md updated with decisions (τ, chunk size, prompt versions).

*AI prompt: Day 2A (KB ingestion, retriever, LLM gateway) — text not received.*
*AI prompt: Day 2B (tools, function calling, four core agents) — text not received.*

## Day 3: Multi-agent orchestration, frontend, error handling, Docker

≈ 8 h · buffer 45 min · depends on: Days 1–2

**Objective:** one click in the UI runs the full graph, including on-demand specialists, the verifier and human review, inside Docker Compose. Failures degrade gracefully.

| # | Task | Time |
|---|---|---|
| 3.1 | Graph: schemas/state.py (RCAState with reducers, Budget), orchestration/nodes.py (thin adapters with an error-capturing wrapper that writes agent_steps), routing.py (specialist registry and the route functions), budget.py, graph.py (wiring as in §3.6, PostgresSaver in schema orchestration, recursion_limit=25). | 1.5 h |
| 3.2 | On-demand agents: agents/cascade.py, agents/change.py, expand_search node, agents/verifier.py (deterministic citation check plus an optional LLM grounding call), the human_review node with interrupt(), and finalize (persists rca_reports, run metrics). | 1.25 h |
| 3.3 | Service + API: services/rca_service.py (start run → background thread, resume, get run, list incidents) and FastAPI routes: GET /health, GET /incidents, POST /analyze (returns run_id, 202), GET /runs/{id} (status, steps, report), POST /runs/{id}/review. Exception handlers: 422 for validation, 503 for DB/LLM unavailable, never a raw 500 with a stack trace. | 1 h |
| 3.4 | Streamlit UI: incident picker (+ "custom incident" form), Analyze button, polling progress via st.status, an agent-trace table (agent, status, duration, tools, tokens, which specialists ran and why), a report card (category, origin, confidence bar, summary, reasoning steps with ref chips, fix steps with risk, verification steps), an evidence expander, warning chips (injection flags, fallback model, quota), and the review form (approve / correct / reject). | 1.5 h |
| 3.5 | Error handling hardening: implement and test every row of the error matrix (§3.10) using fakes: 429 storm, invalid JSON, quota exhausted, empty window, KB miss, hallucinated citation, tool error, DB down at start. | 1 h |
| 3.6 | Docker: docker/app.Dockerfile (uv, --locked, non-root, FastEmbed cache volume), docker/ui.Dockerfile, compose with api, ui, seed (profile), health checks, depends_on: condition: service_healthy, read-only data mounts (never data/eval into api). | 1 h |
| 3.7 | End-to-end: run 5 dev incidents from the UI inside Docker; fix bugs; update DESIGN.md, AGENTS.md and TASK.md. | 0.75 h |

**Files:** src/rca/schemas/{state,api}.py, orchestration/{graph,nodes,routing,budget}.py, agents/{cascade,change,verifier}.py, services/rca_service.py, api/{main,routes,errors}.py, ui/streamlit_app.py, docker/{app,ui}.Dockerfile, docker-compose.yml (extend), tests/unit/test_routing.py, tests/integration/test_graph_e2e.py, tests/integration/test_api.py, tests/unit/test_error_matrix.py

**Dependencies.** Add langgraph, langgraph-checkpoint-postgres, fastapi, uvicorn[standard], streamlit, httpx (UI → API client and API tests).

**Expected outputs:** `docker compose up` starts db, api and ui; the seed profile loads data. The INC-2041 analogue shows cascade + change specialists activated. An UNKNOWN case pauses for review and resumes after approval. An invalid API key produces a deterministic report, not a crash.

**Testing and verification:**
- Routing unit tests: each trigger combination selects the right nodes (none / cascade / change / both).
- E2E test (fake LLM): the graph reaches finalize; budgets are respected; agent_steps rows written; resume after interrupt() works via Command(resume=…).
- API tests: 202 on analyze, 404 for unknown run, 422 for bad input, review flow transitions awaiting_review → completed.
- From a fresh clone: cp .env.example .env (add key) → docker compose up -d db → docker compose --profile seed run --rm seed → docker compose up -d api ui → the UI works.
- `docker compose exec api id -u` is not 0.

**Acceptance criteria / definition of done:** All 40 incidents can be analysed through the API without unhandled exceptions (fake or live LLM). Human review works end-to-end, and reviews are stored. Every error-matrix row has a passing test. LangGraph imports exist only in orchestration/ (grep test).

*AI prompt: Day 3A (LangGraph orchestration, specialists, verifier, human review) — text not received.*
*AI prompt: Day 3B (FastAPI, Streamlit UI, error matrix, Docker Compose) — text not received.*

## Day 4: Evaluation, security testing, performance, bug fixes, documentation, demo

≈ 8 h · buffer 45 min · depends on: Days 1–3

**Objective:** prove the POC with numbers, harden it, and deliver a rehearsed demo plus a report your manager can act on.

| # | Task | Time |
|---|---|---|
| 4.1 | Evaluation harness eval/run_eval.py --split dev\|test: runs incidents through the service (auto-approving reviews), computes metrics (§8.1), writes eval.results, reports/eval_<date>.md and .csv, with a per-difficulty breakdown. | 1.5 h |
| 4.2 | Tune on dev only (max 2 iterations): τ, k, prompt wording, confidence caps. Then one run on the test split. Freeze and record the commit hash. | 1 h |
| 4.3 | LLM-as-judge sample (optional, 10 test cases, ~20 calls): rubric scores for solution correctness (1–5) and groundedness, with the judge prompt in eval/judge.md. Spot-check 5 judgements by hand. | 0.5 h |
| 4.4 | Security tests (tests/security/): injection suite (logs + KB + incident text), masking audit of recorded payloads, role permissions, API fuzz (oversize, bad IDs, SQL meta-characters, unknown fields), tool allow-list, secrets scan, leakage tests. | 1.25 h |
| 4.5 | Performance: measure p50/p95 latency, LLM calls and tokens per run, and retrieval time. Optimise the top issue (usually prompt size or thinking level). Record before/after. | 0.75 h |
| 4.6 | Bug fixes from the eval error analysis (look at every wrong top-1 case). | 1 h |
| 4.7 | Documentation: finalise README.md, EVALUATION.md (results + caveats), SECURITY.md (final + backlog), TEST_PLAN.md, TASK.md (done/next). | 0.75 h |
| 4.8 | Demo prep: script (§8.5), rehearse twice, record a backup screen capture, write a one-page summary for your manager (results, cost, risks, pilot proposal). | 0.75 h |

**Files:** src/rca/eval/{run_eval,metrics,report,judge}.py, eval/judge.md, tests/security/{test_injection,test_masking_audit,test_roles,test_api_fuzz,test_allowlist,test_secrets,test_no_leakage}.py, tests/eval/test_metrics.py, reports/eval_*.md|csv, README.md, EVALUATION.md, SECURITY.md, TEST_PLAN.md, TASK.md, docs/demo_script.md, docs/manager_summary.md

**Dependencies.** No new runtime dependencies. Optional dev: tabulate for markdown tables (or format by hand).

**Expected outputs:** Evaluation report on the 25-case test split. Green security suite. Latency/token table. Final docs, demo script, backup recording, manager summary.

**Testing and verification:**
- Metric functions have unit tests with hand-computed expected values (e.g. MRR of a known ranking).
- The test split was run exactly once after freezing (commit hash in the report).
- The whole suite `uv run pytest -q` passes inside the api container as well as locally.
- The demo works from a cold start (`docker compose down -v` → full bring-up) in under 10 minutes.

**Acceptance criteria / definition of done (= POC done):** Success criteria in §8.2 met, or any shortfall explained with error analysis and a concrete fix. Security checklist (§5.1) fully ticked. Demo checklist (§8.5) rehearsed. A new person can run the POC from README.md alone.

### AI prompt: Day 4A (evaluation harness and metrics)

```
(Paste the PROJECT CONTEXT block above this line.)

PHASE: Day 4A: evaluation harness, metrics and report.
Prerequisite: Days 1–3 complete (service layer runs incidents end-to-end; eval.ground_truth loaded; split
column dev/test).

Build (all code under src/rca/eval/, the ONLY place allowed to read schema eval, using the rca_eval role):
1. metrics.py (pure functions + unit tests in tests/eval/test_metrics.py):
   top1_accuracy (predicted category == root_cause_category; for difficulty "unknown" correct iff UNKNOWN),
   top3_accuracy (true category in {predicted} ∪ alternative_hypotheses categories, or in
   acceptable_categories for ambiguous cases), origin_accuracy, abstention_rate on unknown cases,
   false_abstention_rate on known cases, recall_at_k and mrr over relevant_doc_ids vs retrieved doc ids,
   citation_validity (share of cited ids that exist AND were retrieved in the run; target 1.0),
   fix_action_coverage (share of key_fix_actions matched in recommended_fix: case-insensitive keyword
   match OR cosine ≥ 0.75 using the local embedder), success_rate (runs completed or awaiting_review
   without error), latency p50/p95, mean LLM calls and tokens per run.
2. run_eval.py: CLI rca-eval --split dev|test [--limit N] [--no-llm]: for each incident start a run
   via services.rca_service, auto-approve reviews (recorded as such), collect outputs, compute metrics,
   insert eval.results, and write reports/eval_{split}_{timestamp}.md and .csv with: overall table, per-
   difficulty table, per-category confusion summary, list of failures with predicted vs. expected and
   the top evidence, model ID, commit hash (git rev-parse), settings snapshot (τ, k, thinking levels).
   Respect the LLM quota: sequential runs, rely on the cache, stop gracefully on QuotaExhausted and report
   partial results.
3. judge.py + eval/judge.md (optional): for a sample of N cases, ONE gateway call per case scoring
   solution correctness 1–5 and groundedness 1–5 against ground truth key_fix_actions and the retrieved
   evidence, with a short justification; aggregated in the report and clearly labelled "LLM-judged".

Acceptance: metric unit tests pass with hand-computed expectations; rca-eval --split dev --limit 3
produces a report; the report is readable and reproducible.
```

### AI prompt: Day 4B (security tests, performance, docs and demo)

```
(Paste the PROJECT CONTEXT block above this line.)

PHASE: Day 4B: security test suite, performance pass, documentation and demo assets.
Prerequisite: Day 4A complete.

Build:
1. tests/security/: test_injection.py (logs, KB docs and incident text containing instruction-like
   content are quarantined before any gateway call; the five injected dataset incidents still produce
   the ground-truth category with the fake LLM; the system prompt contains the untrusted-data rule);
   test_masking_audit.py (with LLM_LOG_PAYLOADS=true, recorded payloads contain no emails, card numbers,
   phones, IPs, JWT/bearer/API keys); test_roles.py (grant matrix incl. eval denial for rca_app and
   rca_agent_ro, read-only + statement_timeout for rca_agent_ro); test_api_fuzz.py (oversize body,
   malformed incident ids, SQL meta-characters, unknown fields, huge window → 422, never 500);
   test_allowlist.py; test_secrets.py (no "AIza" or "GEMINI_API_KEY=" with a real-looking value in the repo
   tree except .env.example placeholders; .env ignored by git and docker); test_static_rules.py (no
   google.genai import outside llm/gemini_client.py, no langgraph import outside orchestration/, no
   f-string SQL patterns).
2. scripts/perf_report.py: runs 10 dev incidents (cache disabled for 5, enabled for 5) and prints p50/p95
   latency, LLM calls/run, tokens in/out/thinking per run, retrieval ms; writes reports/perf_*.md.
3. Documentation: update README.md (quick start verified, demo steps, limitations), EVALUATION.md (paste
   the final test-split tables + caveats: synthetic data, n=25, single model), SECURITY.md (OWASP LLM
   Top-10 2025 mapping, roles, masking, free-tier data-use statement, production backlog),
   TEST_PLAN.md (final test inventory and how to run), TASK.md (done / next steps).
4. docs/demo_script.md (10-minute script: problem → architecture slide → live run of a cascading incident
   → unknown incident abstains and requests review → resilience: invalid key → deterministic report →
   evaluation results → next steps) and docs/manager_summary.md (one page: what was built, results vs.
   targets, cost, risks, pilot proposal).

Acceptance: the whole test suite passes; the perf report exists; the docs are consistent with the code;
the demo script references real incident IDs from the dataset.
```
