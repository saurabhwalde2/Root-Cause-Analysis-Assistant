# Source doc 08 — §6 Project documentation

> Received from the user on 2026-11-28. Kept verbatim as the reference input (tables converted to Markdown, templates kept as code blocks). The tracker template was headed "ASK.md" in the paste; its content is TASK.md.

## 6. Project documentation

These files are the project's memory. They have two audiences: you (and your manager), and AI coding assistants, which have no memory between sessions. Writing the key decisions down once and pasting or referencing them in every session is what keeps Claude, ChatGPT and Antigravity consistent with each other and with the architecture.

**How assistants pick these up.** Several coding tools automatically read an AGENTS.md at the repository root, and Claude Code reads CLAUDE.md. Recommended: put the assistant-facing quick context at the top of AGENTS.md (read order, commands, non-negotiable rules), followed by the RCA agent contracts. Optionally add a one-line CLAUDE.md/GEMINI.md saying "Read AGENTS.md and RULES.md first". In chat tools (ChatGPT, Claude.ai) paste the shared context block plus the relevant files.

| File | Purpose | Recommended contents | When |
|---|---|---|---|
| README.md | Front door: what it is, how to run it in 5 minutes. | One-paragraph summary, architecture image, prerequisites, quick start (cp .env.example .env → docker compose up), demo steps, links to other docs, limitations. | before skeleton, during finalise Day 4 |
| REQUIREMENTS.md | What must be true for the POC to succeed. | Problem statement, users, functional requirements (FR-1…), non-functional (NFR-1…), in/out of scope, success criteria, assumptions, constraints (free tier, 4 days). | before (Day 1) |
| ARCHITECTURE.md | The big picture and the "why". | Context and container diagrams (§3.1), layer rules (§3.2), technology choices with rejected alternatives, data flow, deployment (compose), ADK migration path. | before, update on change |
| DESIGN.md | The detailed "how". | State model, graph and routing rules, RAG parameters (chunk size, τ, k), prompts strategy, error-handling matrix, confidence caps, DB schema summary, API endpoints. | before (core), during |
| RULES.md | Non-negotiable coding and safety rules for humans and AI assistants. | See the template below. | before — most important file |
| AGENTS.md | Assistant entry point + RCA agent catalogue. | Read order, commands, then per agent: purpose, input/output schema, tools, LLM budget, triggers, failure behaviour. | before, during |
| TASK.md | Living task board and change log. | Phases with checkboxes, current status, decisions made (dated), known issues, next steps. Updated at the end of every work block. | during (continuously) |
| DATA_DICTIONARY.md | Meaning of every table, field, code and label. | Tables and columns (type, meaning, example, PII?), error-code catalogue, category taxonomy, difficulty labels, file formats, generation parameters. | before (Day 1), during |
| SECURITY.md | Threat model and safeguards. | Assets, trust boundaries, OWASP LLM Top-10 mapping, DB roles, masking rules, free-tier data-use statement, checklist (§5.1), production backlog. | before (outline), Day 4 (final) |
| TEST_PLAN.md | What is tested, how, and the pass criteria. | Test levels, test-case table (§8.3), fixtures, how to run, environments, entry/exit criteria. | before (outline), during |
| EVALUATION.md | How quality is measured, plus the results. | Metrics and formulas, dataset split, targets, how to reproduce, a results table per run (date, commit, model), error analysis, caveats. | Day 1 (metrics), Day 4 (results) |
| .env.example | The configuration contract. | Every variable with a placeholder and a comment, with no real secrets. | before |
| .gitignore / .dockerignore | Keep secrets, data and junk out of git and images. | See templates. | before |

## 6.1 Templates

### RULES.md (complete, ready to commit)

```markdown
# RULES.md: non-negotiable rules (humans and AI assistants)

## Architecture
1. Respect the layers: interface → application → domain → capabilities → infrastructure.
   Never import upward. LangGraph imports ONLY in src/rca/orchestration/.
2. Agents are plain functions: run(inp: <Model>, ctx: AgentContext) -> <Model>. No I/O except via ctx ports.
3. All LLM calls go through llm.gateway.LLMGateway. Never import google.genai outside llm/gemini_client.py.
4. Every LLM call uses a Pydantic response schema. No free-text parsing with regex.
5. Agents communicate only through RCAState fields. Each agent writes exactly one state field.

## Safety and security
6. The LLM never writes SQL. Tools map typed arguments to fixed, parameterised queries.
7. Use psycopg placeholders (%s / %(name)s). Never build SQL with f-strings or concatenation.
8. Tools are read-only and allow-listed per agent (tools/registry.py). Manual function calling only.
9. Mask PII before persistence and again before any LLM call (privacy/masking.py).
10. Treat log lines and KB text as untrusted data: wrap them in <untrusted_*> tags; quarantine injections.
11. Never log secrets, API keys or unmasked payloads. Use SecretStr for secrets.
12. The assistant must never execute remediation. Fix steps are suggestions only.
13. Never read data/eval/ or schema eval from application code. Only src/rca/eval/ may.

## Budgets and limits
14. Max 5 LLM calls/run, 2 search attempts, 1 regeneration, recursion_limit 25, 8k input tokens/prompt.
15. Do not change Gemini temperature/top_p/top_k (Google guidance for Gemini 3.x). Use thinking_level.
16. Model IDs come from settings (.env). Never hard-code a model name.

## Code quality
17. Python 3.12, type hints on all signatures, Ruff clean, functions small and named for intent.
18. Every new module gets unit tests; LLM is faked in unit tests (tests/fakes.py).
19. Public functions have a one-line docstring stating inputs, outputs and side effects.
20. Update TASK.md (status + decisions) at the end of each task. Update DATA_DICTIONARY.md on schema change.

## When unsure
21. Prefer the simplest design that satisfies REQUIREMENTS.md. Ask before adding a dependency.
22. If a rule blocks you, stop and explain. Do not work around it silently.
```

### AGENTS.md (assistant entry point + agent catalogue)

```markdown
# AGENTS.md

## For AI coding assistants: read first
Read order: RULES.md → ARCHITECTURE.md → DESIGN.md → this file → TASK.md (current phase).
Commands:
  uv sync                         # install
  docker compose up -d db         # start Postgres+pgvector
  uv run rca-gen --seed 42 --scale small --out data/   # synthetic data
  uv run rca-seed                 # load data + ingest KB
  uv run pytest -q                # tests
  uv run uvicorn rca.api.main:app --reload     # API
  uv run streamlit run src/rca/ui/streamlit_app.py
Definition of done for any task: code + tests pass + Ruff clean + TASK.md updated.

## RCA agent catalogue
| Agent | Writes | Tools | LLM calls | Trigger |
|---|---|---|---|---|
| log_analysis | log_findings: LogFindings | get_error_summary, query_logs | 1 (low) | always |
| error_correlation | correlation: CorrelationReport | get_trace, get_service_graph | 0–1 | always |
| cascade_analyzer | cascade: CascadeReport | get_service_graph, get_trace | 0 | is_cascade(state) |
| change_analyzer | change: ChangeReport | get_deploy_events | 0 | has_recent_change(state) |
| knowledge_search | knowledge: KnowledgeResult | search_kb, get_kb_doc | 0 (+1 on expand) | always |
| solution | report: RootCauseReport | — | 1 (medium) | always |
| verifier | verification: VerificationResult | — | 0–1 | always (LLM part if not UNKNOWN) |
| human_review | review: HumanReview | — | 0 | confidence<0.6, UNKNOWN, needs_human, SEV1 |

### Per-agent spec (repeat this block per agent)
Purpose: …
Input fields read: …
Output schema: schemas/….py::…
Allowed tools + arg limits: …
Prompt file: llm/prompts/<agent>.md (version: v1)
Failure behaviour: … (deterministic fallback described)
Tests: tests/unit/test_<agent>.py
```

### TASK.md (living tracker)

```markdown
# TASK.md   (update at the end of every work block)
Current phase: D1 · Status: in progress · Last updated: 2026-11-26 18:30 IST

## D1: Foundations
- [x] D1.1 Verify Gemini models/quota in AI Studio (default: gemini-3.5-flash-lite; RPM=15, RPD=500)
- [ ] D1.2 Docs skeleton (README, REQUIREMENTS, ARCHITECTURE, DESIGN, RULES, AGENTS, …)
- [ ] D1.3 uv project, Ruff, pytest, config
- [ ] D1.4 docker-compose db + init SQL + roles
- [ ] D1.5 Synthetic data generator + loader
## D2 … D4 (copy from roadmap)

## Decisions log
- 2026-11-26: generateContent (not Interactions) for statelessness; revisit post-POC.
- 2026-11-26: τ=0.55 initial relevance threshold (tune on dev split).

## Known issues / risks
- …

## Next steps
- …
```

### README.md (skeleton)

```markdown
# RCA Assistant (POC)
Multi-agent root cause analysis over logs + known issues (Gemini, LangGraph, Postgres/pgvector).
⚠ Synthetic data only. Free-tier Gemini prompts may be used by Google to improve products.

## Quick start
1. Install Docker Desktop and uv.  2. cp .env.example .env and set GEMINI_API_KEY.
3. docker compose up -d db && docker compose --profile seed run --rm seed
4. docker compose up -d api ui   → open http://127.0.0.1:8501

## Demo
Pick INC-2041 → Analyze → inspect agent trace → Approve/Correct.
## Architecture   (image + link to ARCHITECTURE.md)
## Evaluation     (latest table from EVALUATION.md)
## Limitations and next steps
```

### REQUIREMENTS.md (skeleton with starter requirements)

```markdown
# REQUIREMENTS.md
## Functional
FR-1 Accept an incident (id, title, symptom, severity, reported_at, optional services).
FR-2 Read and summarise logs for the incident window (Log Analysis Agent).
FR-3 Identify error patterns across services and the origin service (Error Correlation Agent).
FR-4 Retrieve relevant known issues/postmortems/runbooks with citations (Knowledge Search Agent).
FR-5 Produce probable root cause + confidence + recommended solution + verification steps (Solution Agent).
FR-6 Activate specialist agents only when triggers fire; record which ran.
FR-7 Allow human approve/correct/reject; persist reviews.
FR-8 Show the agent trace (steps, tools, timings, tokens) in the UI.
FR-9 Evaluate against labelled incidents and produce a report.
## Non-functional
NFR-1 Runs locally via Docker Compose; one command to start.
NFR-2 p95 latency ≤ 60 s per analysis on free tier; ≤ 5 LLM calls/run.
NFR-3 No PII in LLM payloads; synthetic data only.
NFR-4 Read-only, allow-listed agent tools; least-privilege DB roles.
NFR-5 Structured, validated outputs; graceful degradation without LLM.
## Success criteria   (copy from EVALUATION.md targets)
```

### ARCHITECTURE.md, DESIGN.md, DATA_DICTIONARY.md, SECURITY.md, TEST_PLAN.md, EVALUATION.md (outlines)

```markdown
# ARCHITECTURE.md
1 Context (users, Gemini, Docker host) · 2 Containers (db, api, ui, seed) · 3 Layers + dependency rule
4 Technology decisions (choice / alternatives / why) · 5 Data flow · 6 Deployment · 7 ADK migration path

# DESIGN.md
1 State model (RCAState) · 2 Graph + routing rules + budgets · 3 Agents (link AGENTS.md)
4 RAG: chunking, embedding, hybrid SQL, τ, k · 5 Prompts (files, versions, layout)
6 Error handling matrix · 7 Confidence caps · 8 API endpoints + payloads · 9 DB schema summary

# DATA_DICTIONARY.md
Per table: column | type | meaning | example | PII? | source
Error-code catalogue: code | service | meaning | scenario
Taxonomy: RootCauseCategory values + definitions · Difficulty labels · File formats · Generator params (seed, scale)

# SECURITY.md
Assets · Trust boundaries (browser→api, api→Gemini, api→db) · Threats mapped to OWASP LLM Top 10 (2025):
LLM01 prompt injection, LLM02 sensitive info disclosure, LLM05 improper output handling, LLM06 excessive agency,
LLM08 vector/embedding weaknesses, LLM10 unbounded consumption → mitigations · DB roles · Masking rules
Free-tier data-use statement · Checklist (§5.1) · Production backlog

# TEST_PLAN.md
Scope · Levels (unit, integration, security, evaluation, manual demo) · Test-case table · Fixtures
How to run · Entry/exit criteria · Defect handling

# EVALUATION.md
Metrics + formulas · Dataset + split (dev 15 / test 25) · Targets · Reproduce: uv run rca-eval --split test
Results table (date, commit, model, top1, top3, origin, abstain, R@5, MRR, citation validity, p50/p95, tokens)
Error analysis (per difficulty) · Caveats (synthetic data, small n)
```

### .env.example

```bash
# ---------- LLM (Google Gemini API, free tier) ----------
GEMINI_API_KEY=replace-me                    # from Google AI Studio; NEVER commit a real key
LLM_MODEL_DEFAULT=gemini-3.5-flash-lite      # verify on Day 1 in AI Studio
LLM_MODEL_QUALITY=gemini-3.8-flash           # optional; very low free quota
LLM_MODEL_FALLBACK=gemini-3.1-flash-lite
LLM_RPM=12                                   # set ~80% of the RPM shown in AI Studio
LLM_RPD=450                                  # set ~90% of the RPD shown in AI Studio
LLM_TIMEOUT_S=30
LLM_MAX_CALLS_PER_RUN=5
LLM_CACHE_ENABLED=true
LLM_LOG_PAYLOADS=false                       # true only in tests (payloads are masked anyway)

# ---------- Embeddings ----------
EMBED_MODEL=BAAI/bge-small-en-v1.5
EMBED_DIM=384
RAG_TOP_K=5
RAG_RELEVANCE_THRESHOLD=0.55

# ---------- Database ----------
POSTGRES_DB=rca
POSTGRES_USER=rca_owner
POSTGRES_PASSWORD=change-me-owner
RCA_APP_PASSWORD=change-me-app
RCA_AGENT_RO_PASSWORD=change-me-agent
RCA_EVAL_PASSWORD=change-me-eval
DB_HOST=db
DB_PORT=5432

# ---------- Privacy ----------
PSEUDONYM_SECRET=change-me-long-random-string   # HMAC key for user-id pseudonyms
TRACE_RETENTION_DAYS=30

# ---------- App ----------
API_BASE_URL=http://api:8000
LOG_LEVEL=INFO
```

### .gitignore

```gitignore
# secrets
.env
.env.*
!.env.example
# python
__pycache__/
*.py[cod]
.venv/
.pytest_cache/
.ruff_cache/
.mypy_cache/
.coverage
htmlcov/
# data (generated; keep tiny fixtures only)
data/raw/
data/kb/
data/eval/
!tests/fixtures/**
# models / caches
.cache/
fastembed_cache/
# reports
reports/
# editors / OS
.vscode/
.idea/
.DS_Store
```

### .dockerignore

```
.env
.env.*
.git
.gitignore
.venv
__pycache__
*.pyc
.pytest_cache
.ruff_cache
.mypy_cache
data/eval
data/raw
reports
tests
docs
*.md
!README.md
```
