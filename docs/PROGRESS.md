# Progress log

Single place to see where the project stands. Newest entries on top.

## Status

**Phase:** Intake complete (§1–§10 received and reviewed). Building waits for the user to say "start".
**Optional, not blocking:** the six Day 1A–3B AI prompts (needed only for other AI tools; I can write equivalents).

### What "start" kicks off (Day 1)
1. `git init` with `.gitignore`, `.gitattributes` and `.dockerignore` before anything else (R69, R44).
2. Docs v1 at the repo root, with every review fix folded in: RULES, AGENTS (corrected context block, R82), CLAUDE, REQUIREMENTS, ARCHITECTURE, DESIGN, DATA_DICTIONARY, TASK (decisions log starts from the review), SECURITY/TEST_PLAN/EVALUATION/ANALYTICS outlines.
3. uv project, config, taxonomy, schemas (contracts layer 0), DB in Docker with 4 schemas + 4 roles + grant tests.
4. Synthetic data generator (scale=small first, then medium at 72 h), masking, loader.

### What only you can do (Day 1, task 1.1)
- Create the Gemini API key in AI Studio and restrict it to the Generative Language API. Put it in `.env` yourself; I won't see or handle it (R89).
- Read the real RPM/RPD for the three models from the rate-limit page and tell me the numbers.
- Confirm the key's Google Cloud project has **no billing account** linked, so spend stays ₹0 (R99).
- Have Docker Desktop, git and uv installed.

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

## Planned docs (created once building starts)

The file set from §6, at the repo root, as §3.11 lays it out. `docs/` keeps the source material, this log and the review.

| Doc | Purpose | Covers your ask for |
|-----|---------|------|
| `README.md` | What it is, quick start (PowerShell and Docker), demo steps, limitations | — |
| `REQUIREMENTS.md` | FR-1…FR-9, NFR-1…NFR-5, scope, success targets | — |
| `ARCHITECTURE.md` | Context, containers, layers (with contracts layer 0), tech choices, data flow, deployment, ADK path | **architecture** |
| `DESIGN.md` | State, graph + routing + budgets, RAG parameters, prompts, error matrix, confidence caps, API, DB summary | — |
| `RULES.md` | Non-negotiable rules (§6 template + R71–R73) | — |
| `AGENTS.md` + `CLAUDE.md` | Assistant entry point + agent catalogue; CLAUDE.md is a one-line pointer | — |
| `TASK.md` | Day-by-day checklist, **the single dated decisions log** (each entry names its review finding), known issues, prompt changes | — |
| `DATA_DICTIONARY.md` | Every table/column (with PII flag), error codes, taxonomy, file formats, generator settings | — |
| `SECURITY.md` | Threat model (OWASP LLM Top 10 incl. LLM09), roles, masking, free-tier statement, §5.1 checklist, backlog | — |
| `TEST_PLAN.md` | Test levels, test-case table, fixtures, how to run, entry/exit criteria | **testing** |
| `EVALUATION.md` | Metrics, dev/test split, targets, results per run with intervals, calibration, error analysis | — |
| `ANALYTICS.md` | Operational metrics: latency (with/without rate-limit wait), LLM calls and quota, cache hit rate, fallback rate, review/approval rate, time-to-diagnose estimate | **analytics** |
| `.env.example`, `.gitignore`, `.dockerignore`, `.gitattributes` | Config contract and repo hygiene (§6 templates + R75–R78, R81) | — |
| `docs/PROGRESS.md` | This log: what changed and why, for you | **progress** |

## Change log

### 2026-11-28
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
