# Architecture

The RCA Assistant takes an incident ("checkout failing since 10:42"), reads the logs around it, works out which service failed first, looks up known issues, postmortems and runbooks, and returns a probable root cause with evidence, a confidence score and a suggested fix. An engineer approves or corrects every answer. It runs on one laptop. The demo holds synthetic data only; masked real exports go into a separate copy with the model off ([README](README.md#your-own-data)).

This document covers the shape of the system and the reasons behind it. The detailed behaviour (state fields, routing rules, thresholds, API payloads) is in [DESIGN.md](DESIGN.md). Every non-obvious choice is logged with its date and reason in the decisions log in [TASK.md](TASK.md).

## 1. Context

```mermaid
flowchart LR
    eng([On-call engineer]) -->|browser, 127.0.0.1| sys[RCA Assistant<br/>Docker Compose on the laptop]
    sys -->|masked digests only, HTTPS| gem[Gemini API<br/>free tier]
    sys -.->|only if switched on| groq[Groq API<br/>backup]
    sys -.->|cleaned error words,<br/>with a key only| tav[Tavily<br/>web search]
```

| Boundary | What crosses it | Control |
|---|---|---|
| Browser → UI/API | Incident IDs, review decisions, free-text incident descriptions | Ports bound to 127.0.0.1; Pydantic validation; 64 KB body limit (4 MB for adding logs) |
| API → Gemini, or Groq if switched on | Masked log digests (≤ 15 clusters, ≤ 5 samples each), ≤ 5 KB snippets, incident text | Masking twice (ingest + gateway), 8 k tokens per prompt, 5 calls per run and one for the web search |
| API → Tavily, with a key only | Up to 300 characters of the starting error message, or of the ticket when there are no logs | Masked, then stripped of internal codes, system and host names, addresses, paths and IDs; one search per run, 30 a day; off in `config/real.env` |
| API → Postgres | Parameterised SQL only | Four roles; tools use a read-only role with a 5 s timeout |

Embeddings are computed locally, so log and KB text are never sent out for embedding. The free tier lets Google use submitted content to improve its products, which is why only synthetic data may be sent to it (see [SECURITY.md](SECURITY.md)).

## 2. Containers

```mermaid
flowchart TB
    subgraph host[Laptop · Docker Compose · all ports on 127.0.0.1]
        ui[ui<br/>Streamlit :8501]
        api[api<br/>FastAPI :8000<br/>service · graph · agents · tools · gateway]
        db[(db<br/>Postgres 18 + pgvector<br/>:5433 on host)]
        seed[[seed · one-off<br/>generate → mask → load → embed]]
        test[[test · one-off<br/>pytest against db]]
    end
    ui -->|HTTP/JSON| api
    api -->|rca_app pool| db
    api -->|rca_agent_ro pool| db
    seed -->|rca_owner| db
    test --> db
    api -->|HTTPS| gem[Gemini API]
```

| Container | Image | Credentials it receives | Notes |
|---|---|---|---|
| `db` | `pgvector/pgvector:0.8.7-pg18`, by digest | owner + the three role passwords (for `00_roles.sh`) | Data in a named volume. Init scripts run once, on an empty volume. |
| `api` | `docker/app.Dockerfile` | app + agent_ro passwords, Gemini key, optional Groq and Tavily keys, pseudonym secret | Non-root (uid 10001). Embedding model baked into the image. Never mounts `data/eval`. |
| `ui` | same image, different command | `API_BASE_URL` only | Talks to the API, never to the database. |
| `seed` | same image, profile `seed` | owner credentials, pseudonym secret | Generates the dataset inside the container from a fixed seed, then loads it. A fresh clone needs no files under `data/`. |
| `import` | same image, profile `import` | owner credentials, pseudonym secret | Runs `rca-import` on the files in `imports/`, for the separate copy that `config/real.env` starts. |
| `test` | same image + dev dependencies, profile `test` | test-role credentials | Runs the pytest suite inside Docker; `tests/` is mounted read-only. |

One Dockerfile for api, ui, seed, import and test keeps the build to a single step. Tunable settings (thresholds, timeouts, budgets) live in the committed `config/rca.env` and reach the containers through `env_file`. Secrets live only in `.env` and are passed one variable at a time, to the services that need them.

## 3. Layers

Code is organised in layers. A module may import from its own layer or any layer below it, never from a layer above. `tests/unit/test_layers.py` enforces this by scanning imports.

| Layer | Modules | Imports allowed |
|---|---|---|
| 1 · Interface | `api/`, `ui/`, `importing/`, `data_gen/`, `eval/` | 2 to 5, 0 |
| 2 · Application | `services/`, `orchestration/` | 3 to 5, 0 |
| 3 · Domain | `agents/`, `llm/prompts/*.md` | 4 to 5, 0 |
| 4 · Capabilities | `tools/`, `rag/` (all but the embedder), `llm/gateway.py`, `privacy/`, `security/` | 5, 0 |
| 5 · Infrastructure | `db/`, `llm/gemini_client.py`, `llm/groq_client.py`, `web/tavily_client.py`, `llm/cache.py`, `llm/rate_limiter.py`, `rag/embedder.py`, `config.py`, `log_format.py` | 0 |
| 0 · Contracts | `schemas/`, `errors.py`, `taxonomy.py` (services and error codes come from the catalog file `RCA_CATALOG`, by default `catalogs/demo.toml`) | Pydantic and the standard library only |

Contracts sit at the bottom so that tools, repositories and agents can all return the same Pydantic types without importing upward. Two further import rules are enforced by tests: `google.genai` appears only in `llm/gemini_client.py`, and `langgraph` appears only in `orchestration/`.

**Wiring.** `services/deps.py` builds what a process needs once: a connection pool for the repository (`rca_app`, autocommit, so a failed run leaves no open transaction), a separate pool for the tools (`rca_agent_ro`, read-only transactions with a 5 s statement timeout), the embedder and the gateway. `Deps.context(...)` hands one agent step its `AgentContext`. `Deps` is a context manager, so scripts write `with build_deps(settings) as deps:` and the pools close on exit.

The layering keeps the system easy to change in three ways:

- Testable without a model or a database. Agents receive their ports (gateway, tools) through an `AgentContext`. Unit tests pass `FakeLLMGateway` and in-memory tools.
- The orchestrator can be swapped. LangGraph nodes are thin adapters around plain `agents/*.run(inp, ctx)` functions. The plain-Python fallback, or a later Google ADK workflow, replaces `orchestration/` and nothing else.
- The provider can be swapped. Only `gemini_client.py` knows about Google, and only `groq_client.py` about Groq, the optional backup. A different model or provider means a new client behind the same `LLMGateway` port.

## 4. The agent graph

```mermaid
flowchart TB
    S((start)) --> IG[intake_guard<br/>validate · mask · window]
    IG -->|invalid| E1((422))
    IG --> LA[log_analysis<br/>1 to 2 LLM calls · tools]
    LA --> EC[error_correlation<br/>deterministic]
    EC --> SEL{specialists?}
    SEL -->|cascade pattern| CA[cascade_analyzer]
    SEL -->|change ≤ 30 min before onset| CH[change_analyzer]
    SEL -->|neither| KS
    CA --> KS[knowledge_search<br/>hybrid retrieval]
    CH --> KS
    KS --> REL{relevant?}
    REL -->|no, first attempt| EX[expand_search<br/>≤ 1 LLM call]
    EX -->|expanded hits| SO
    REL -->|yes, or retried| SO[solution<br/>1 LLM call]
    SO --> VE[verifier<br/>citations + 0 to 1 LLM call]
    VE -->|unsupported claims,<br/>first time| SO
    VE --> NR{needs review?}
    NR -->|conf < 0.6 · UNKNOWN ·<br/>ungrounded · check skipped · SEV1 ·<br/>origin moved · no single origin ·<br/>competing evidence · window cut short| HR[human_review<br/>interrupt]
    NR -->|also UNKNOWN, no match or<br/>undocumented code| WS[web_search<br/>1 search + 1 LLM call]
    WS --> HR
    NR -->|no| FI[finalize]
    HR --> FI
    FI --> T((end))
```

The graph is fixed, so the model never chooses the procedure. It fills in the steps that need language understanding: summarising log clusters, writing the root-cause report, and checking that the report's claims are supported. Everything that can be computed is computed: error clustering is SQL; the timeline, earliest failing span, dependency walk and change matching are Python; the retrieval query is built from codes and services.

**On-demand agents** come from a registry in `orchestration/routing.py`. Each entry has a trigger (a pure function of the state) and an LLM cost. Adding a specialist means one agent file, one registry entry and one routing test. The model can *suggest* a specialist through an enum field; the suggestion is noted in the trace, but only the trigger starts a specialist.

**Agents share one state object and never call each other.** Each agent reads the fields it needs from `RCAState` and writes one output field. LLM-calling nodes also update the shared `budget`, and any node may append to `activated_agents` and `errors`. Every hand-off can be inspected in the run trace.

## 5. Bounded reasoning

The run is bounded on every axis, so it always ends in `completed`, `awaiting_review` or `failed`, and never hangs.

| Limit | Value | Enforced by |
|---|---|---|
| LLM calls per run | 5 (2 reserved for solution + verifier) | `Budget` in state; the gateway refuses to exceed the node's allowance |
| Tokens per run | 18 k (input estimate checked before each call) | `Budget.tokens_used` |
| Input tokens per prompt | 8 k | local estimate in the gateway |
| Tool calls per agent turn | 3 | the tool round in `agents/tool_round.py` (allow-list in `tools/registry.py`) |
| Search attempts / regenerations | 2 / 1 | `Budget` + routing |
| Graph steps | 25 | `recursion_limit` |
| Wall-clock per run | 180 s | checked before every step and every LLM attempt or retry. It limits model time: past it, the remaining steps still run, without the model, so the run ends with a report |
| SQL per statement | 5 s (tools), 15 s (app) | role settings |

When a node can't afford its LLM call, it runs its deterministic path. When nothing from the LLM is usable, the run returns the **deterministic report**: the earliest failing service from correlation, the best-matching known issue and its resolution steps, confidence capped at 0.4, and review required. That report and the `--no-llm` evaluation baseline are the same code path.

Confidence is never taken from the model alone. The final value is `min(model confidence, caps)`, where the caps come from evidence the code can check: no relevant KB match, the incident's error code absent from the KB, an unclear correlation pattern, or claims the verifier couldn't support. Details are in [DESIGN.md §7](DESIGN.md#7-confidence).

## 6. Retrieval

```mermaid
flowchart LR
    Q[query from codes,<br/>origin, symptom,<br/>change type] --> V[vector top-20<br/>bge-small · HNSW]
    Q --> F[full-text top-20<br/>OR-joined terms]
    V --> R[RRF k=60<br/>+ exact error-code boost]
    F --> R
    R --> G[≤ 2 chunks per doc<br/>relevance gate]
    G --> P[top 5 snippets<br/>with stable IDs]
```

Known issues, postmortems and runbooks are Markdown files with YAML front-matter. Ingestion splits them by heading, prefixes each chunk with a short header (`[known_issue KI-007 | payment-service | PAY-4012]`), embeds it locally with FastEmbed (`BAAI/bge-small-en-v1.5`, 384-d, passage mode) and upserts it idempotently by content hash.

Error codes such as `PAY-4012` are exact tokens that embeddings blur, so retrieval combines three signals in one SQL statement: cosine similarity, Postgres full-text rank, and an exact match on the document's `error_codes` array. Reciprocal Rank Fusion merges the rankings without calibrating their scores against each other. The relevance threshold τ is tuned on the dev split; the unknown-scenario cases are what set it.

Every snippet the solution sees carries a stable ID (`kb:KI-007#c2`, `log:88123`, `chg:CHG-311`). The verifier accepts a citation only if that exact ID was returned to this run.

## 7. Data

```mermaid
erDiagram
    services ||--o{ log_events : emits
    services ||--o{ change_events : has
    incidents ||--o{ analysis_runs : analysed_by
    analysis_runs ||--o{ agent_steps : contains
    agent_steps ||--o{ tool_calls : makes
    analysis_runs ||--o{ llm_calls : spends
    analysis_runs ||--o| rca_reports : produces
    analysis_runs ||--o{ human_reviews : reviewed_in
    analysis_runs ||--o| web_suggestions : suggests
    documents ||--o{ chunks : split_into
```

One Postgres instance, four schemas:

| Schema | Contents | Who can read it |
|---|---|---|
| `app` | services, logs, change events, incidents and their status and assignment history, accounts and sign-ins, runs, steps, tool calls, LLM calls, reports, reviews, learned-fix drafts, response cache | app (all except `dataset_tag`), agent tools (logs, changes, services only) |
| `kb` | documents, chunks (vector + tsvector) | app, agent tools |
| `orchestration` | LangGraph checkpoints (created by the checkpointer) | app |
| `eval` | ground truth, results | evaluation role only |

| Role | Used by | Can do |
|---|---|---|
| `rca_owner` | init scripts, seed job | everything; never used by the running API |
| `rca_app` | API, service layer, checkpointer | read/write its own tables (reviews, model calls and tool calls: insert only), create tables only in `orchestration`; DELETE only on `app.sessions` (signing out) and on the checkpoint tables it owns there; no `eval` |
| `rca_agent_ro` | agent tools (separate pool) | SELECT on logs (without `dataset_tag`), changes, services, KB; read-only transactions; 5 s timeout |
| `rca_eval` | evaluation harness | read `app`, `kb`, `eval.ground_truth`; insert `eval.results` |

Column-by-column definitions are in [DATA_DICTIONARY.md](DATA_DICTIONARY.md).

## 8. Request lifecycle

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant Svc as rca_service
    participant G as graph
    participant DB as Postgres
    participant LLM as Gemini
    UI->>API: POST /analyze {incident_id}
    API->>Svc: start_run
    Svc->>DB: insert analysis_runs (running)
    API-->>UI: 202 {run_id}
    Svc->>G: invoke (background thread, deadline 180 s)
    loop each node
        G->>DB: tools (rca_agent_ro)
        G->>LLM: masked digest (≤ 5 calls/run)
        G->>DB: agent_steps, tool_calls, llm_calls, checkpoint
    end
    G-->>Svc: final state, or interrupt for review
    Svc->>DB: status completed / awaiting_review
    UI->>API: GET /runs/{id} (poll ~1 s)
    UI->>API: POST /runs/{id}/review
    API->>Svc: resume paused graph, or record review on a finished run
```

The UI polls the API, because polling survives page reloads and needs no websockets. The API is one process: it holds a database lock while it runs, and a second one refuses to start, because the run and review locks live in memory. A database restart drops that lock, so each `/health` check (every 10 seconds in Docker, and on each page) takes it back; if another API got it first, `/health` answers 503 and the page says so. When it stops, running analyses get 30 seconds to finish. When the API starts, it continues any run still `running` from a previous API process after its last saved step, once; a run cut off again is marked `failed` ("interrupted by restart"). An evaluation runs outside the API, so its runs are left alone unless they are too old to be alive.

## 9. Technology choices

| Concern | Choice | Considered | Why this one |
|---|---|---|---|
| Orchestration | LangGraph 1.x (graph + Postgres checkpointer only) | plain Python loop, Google ADK 2.x, CrewAI | Conditional fan-out, bounded loops, `interrupt()` for human review, resumable runs. Plain Python is the fallback if LangGraph costs more than 2 h on Day 3. Conversational multi-agent frameworks are hard to bound on a free-tier budget. |
| LLM | Gemini Flash-Lite via `google-genai`, `generateContent` | Interactions API, Flash, local model | Largest free quota; stateless calls (the graph owns state, and nothing is stored server-side); structured output and manual function calling are well supported. |
| Vector + keyword search | pgvector HNSW + Postgres full-text in the same database | Qdrant, Chroma | One system to run; vectors join metadata; ingestion is transactional. |
| Embeddings | FastEmbed `bge-small-en-v1.5` (ONNX, CPU) | Gemini Embedding 2, bge-base, sentence-transformers | No quota, no data leaving the machine, small image. bge-base is the upgrade if Recall@5 < 0.8. |
| API / UI | FastAPI + Streamlit | Flask, HTMX | A typed API seam the evaluation harness and tests can use; a credible UI without a JS build. |
| DB access | psycopg 3 + plain parameterised SQL | SQLAlchemy | Every query is visible and reviewable for injection and privilege. |
| Packaging | uv with a lockfile | Poetry, pip-tools | Fast, reproducible, `--locked` fails on drift. |

## 10. Deployment

```
cp .env.example .env            # Windows: Copy-Item .env.example .env, then set GEMINI_API_KEY and every change-me value
docker compose up -d db
docker compose --profile seed run --rm seed
docker compose up -d api ui     # open http://127.0.0.1:8501
```

Cold start (`docker compose down -v` to a working UI) is targeted at under 10 minutes, mostly data generation and embedding. The embedding model is in the image, so no download happens at runtime.

## 11. Path to Google ADK

Agents are plain typed functions, tools are plain annotated functions, and the model sits behind a port. Moving to ADK therefore means writing `orchestration/adk_app.py`, which wraps the same agent functions as ADK workflow steps and the same tools as ADK tools. Masking, caching and budgets move into ADK callbacks that call the existing gateway. Agents, tools, RAG, database and evaluation stay as they are.

## 12. Out of scope for the POC

Real log sources and streaming ingestion; metrics and traces as inputs; automatic remediation (the assistant never executes a fix); single sign-on and multi-tenancy; letting the LLM write SQL; fine-tuning and rerankers; production SLAs. The production backlog is in [SECURITY.md](SECURITY.md#production-backlog) and [README.md](README.md#13-status-and-limits).
