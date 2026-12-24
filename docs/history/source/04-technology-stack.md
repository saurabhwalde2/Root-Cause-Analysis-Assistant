# Source doc 04 — §2 Technology stack

> Received from the user on 2026-11-28. Kept verbatim as the reference input (tables converted to Markdown). The diagram the user attached is saved as [04-ports-and-adapters.png](04-ports-and-adapters.png); a text version follows it.

![Ports-and-adapters layout](04-ports-and-adapters.png)

```mermaid
flowchart LR
    LG["Today: LangGraph adapter<br/>orchestration/graph.py"] --> CORE
    ADK["Later: ADK adapter<br/>orchestration/adk_app.py"] -.-> CORE
    CORE["Framework-free core<br/>agents/*.py (typed run functions)<br/>tools/*.py (typed read-only tools)<br/>rag/* · schemas/* · privacy/*<br/>llm/gateway.py (port)"]
    CORE --> GEM["Gemini API<br/>gemini_client.py adapter"]
    CORE --> PG["PostgreSQL + pgvector<br/>db/repositories.py"]
```

*Ports-and-adapters layout: orchestration frameworks and providers are adapters around a framework-free core.*

## 2. Technology stack

Rule of thumb for every choice: free, local where possible, one tool per job, and replaceable behind an interface. No paid services and no extra frameworks (no LangChain agents, no CrewAI, no separate vector DB, no message queue).

### Final stack at a glance

| Layer | Choice (pin in uv.lock) | Why this one | Replaceable alternative |
|---|---|---|---|
| Language | Python 3.12 | Supported by LangGraph (3.10+) and ADK (3.10+), with the best library coverage. 3.12 is the conservative "everything has wheels" choice. | 3.13 |
| LLM | gemini-3.5-flash-lite (default) via google-genai SDK | Stable, free tier, the most generous free quota among current models (reported ~15 RPM / 500 RPD), function calling and structured output supported, positioned by Google for sub-agent tasks. | gemini-3.8-flash (quality; ~20 RPD free), gemini-3.1-flash-lite (fallback), a local model via Ollama |
| Orchestration | LangGraph 1.2.x + langgraph-checkpoint-postgres | Conditional edges for on-demand agents, bounded loops for re-search, interrupt() for human review, Postgres checkpoints for resumable runs and audit. | Plain-Python state machine (§2.3); Google ADK 2.x |
| Database | PostgreSQL 18 | Logs, incidents, runs, traces and the knowledge base in one ACID store, with roles and grants for least privilege. | PostgreSQL 17 |
| Vector store | pgvector 0.8.7 (HNSW, cosine) | Same database, so joins between vectors and metadata, transactional ingestion and no extra service. HNSW gives good recall without training. | Qdrant, Chroma (avoid for POC: an extra service) |
| Keyword search | Postgres full-text (tsvector, GIN) | Error codes like PAY-4012 need exact matching, which pure embeddings handle poorly. Built in, so free. | pg_trgm, ParadeDB BM25 |
| Embeddings | FastEmbed + BAAI/bge-small-en-v1.5 (384-d, MIT) | Runs locally on CPU via ONNX (no PyTorch, small image), no quota and no data egress. Good English retrieval quality for its size. | gemini-embedding-2 at 768-d (free tier, data-use terms apply); bge-base-en-v1.5 (768-d) |
| Backend API | FastAPI + Uvicorn | A typed API with Pydantic models, auto-generated OpenAPI docs, async. Gives a clean seam for a future ADK or other frontend. | Flask (not recommended) |
| Frontend | Streamlit (≥ 1.6x) | Fastest way to build a credible demo UI in Python: forms, expanders, status widgets, dataframes. No JS build. | FastAPI + Jinja/HTMX |
| Validation | Pydantic v2 + pydantic-settings | One schema language for API payloads, agent I/O, LLM response schemas (Gemini accepts Pydantic models) and config. | — |
| DB access | psycopg 3 (+ pool), plain parameterised SQL | Explicit SQL is easy to review for injection and least privilege. Also required by the LangGraph Postgres checkpointer. | SQLAlchemy Core |
| Resilience | tenacity | Retries with exponential backoff and jitter for 429/5xx. | Hand-written retry loop |
| Testing | Pytest (+ pytest-cov) | Unit, integration (against the Docker DB), security and evaluation tests. | — |
| Quality | Ruff (lint + format), mypy (optional) | One fast tool, zero config debates. | Black + Flake8 |
| Dependencies | uv (pyproject.toml + uv.lock) | Fast, reproducible installs. `uv sync --locked` fails if the lockfile and pyproject disagree, which is good for Docker builds. | pip-tools, Poetry |
| Containers | Docker Desktop + Compose v2 | Three services (db, api, ui) plus a one-off seed job, health checks, named volume. | Podman |
| IDE | VS Code or Google Antigravity | Both work. The repo's markdown docs carry the context, so the IDE choice doesn't matter. | PyCharm |

### 2.1 LLM choice and the free tier: details

| Model ID | Status (Nov 2026) | Free tier | Use in this POC |
|---|---|---|---|
| gemini-3.5-flash-lite | Stable, released 21 Jul 2026, no shutdown announced | Yes. Reported ~15 RPM / 500 RPD | Default for all agents. thinking_level: low for extraction, medium for tool loops and synthesis. |
| gemini-3.8-flash | Stable, released 2 Sep 2026, "most intelligent Flash" | Reported ~5 RPM / 20 RPD | Optional LLM_MODEL_QUALITY for the Solution agent during the demo only. Too little quota for development or evaluation. |
| gemini-3.1-flash-lite | Stable; shutdown date 7 May 2027 | Yes | LLM_MODEL_FALLBACK when the default model returns repeated 429/503. |
| gemini-2.5-flash / -lite / -pro | Limited to previous users; not recommended for new projects | Restricted | Do not use. Older tutorials still show these IDs. |
| gemini-3.1-pro-preview, gemini-4-argon | Preview / flagship | Not available on free tier | Not used. |

**Free-tier quota is the main engineering constraint.** Quotas are per Google Cloud project and per model. Google does not publish fixed numbers and says they are not guaranteed. Open AI Studio → your project → rate limits on Day 1 and write the real numbers into .env (LLM_RPM, LLM_RPD). The design keeps you inside them:

- ≤ 5 LLM calls per analysis (log analysis, optional correlation narrative, solution, verifier, plus at most one re-search query rewrite).
- A client-side token bucket set below the limit (e.g. 12 RPM) and a daily counter that stops before the RPD limit.
- A response cache in Postgres keyed by sha256(model + prompt + schema), so re-running the evaluation costs nothing.
- Deterministic code does whatever doesn't need language understanding (counting, grouping, timelines, dependency walks).

**Which Gemini API: generateContent or Interactions?** Google recommends the newer Interactions API for new projects, and generateContent remains fully supported. We choose generateContent for the POC for three reasons. (1) It is stateless: LangGraph already owns conversation and run state, and we don't want log excerpts stored server-side (Interactions stores by default unless store=False). (2) Pydantic response_schema and manual function calling are well documented for it in the Python SDK. (3) Other frameworks (including ADK) commonly sit on it. The choice is isolated in llm/gemini_client.py, so switching is a one-file change.

### 2.2 Technology comparisons

**Agent orchestration**

| Option | Strengths | Weaknesses | Verdict |
|---|---|---|---|
| LangGraph | Explicit graph with typed state; conditional edges; cycles with limits; interrupt() + Postgres checkpointer for human review and resume; streaming of node events to the UI. | Learning curve (reducers, Command); pulls in langchain-core as a dependency. | Chosen. The requirements (conditional agents, controlled loops, human verification) are exactly what it is for. We use only the graph and checkpointer, not LangChain model wrappers. |
| Plain Python orchestrator | Zero dependencies, easiest to debug. | You rebuild checkpointing, resume after human review and tracing yourself. | Fallback if LangGraph blocks you for more than 2 hours on Day 3. Same agent functions, a loop with if routing. |
| Google ADK 2.x | Gemini-native, a graph-based Workflow Runtime in 2.0, built-in eval tooling, Cloud Run deploy. | A larger framework surface; ties orchestration to ADK concepts; more to learn in 4 days. | Future target; the design keeps the door open (§2.3). |
| CrewAI / AutoGen | Fast multi-agent demos. | Conversational agent-to-agent chatter is harder to bound, test and audit, and spends more tokens. | Not chosen: it conflicts with the free-tier budget and controlled reasoning. |

**Frontend**

| Option | Effort | Demo quality | Verdict |
|---|---|---|---|
| Streamlit UI + FastAPI backend | Medium (2 containers) | Good; clean API seam | Recommended. The API makes the system testable without a UI and ready for other clients (ADK web, Slack bot). |
| Streamlit only | Low | Good | Scope-cut option #3. |
| FastAPI + HTML/HTMX | Higher (templates, JS, CSS) | Most polished | Too much UI work for 4 days. |

**Embeddings**

| Option | Dims | Runs where | Cost / quota | Privacy | Verdict |
|---|---|---|---|---|---|
| FastEmbed BAAI/bge-small-en-v1.5 | 384 | Local CPU (ONNX) | Free, unlimited | Data stays local | Chosen |
| FastEmbed BAAI/bge-base-en-v1.5 | 768 | Local CPU | Free, slower | Local | Upgrade if Recall@5 < 0.8 |
| gemini-embedding-2 | 128–3072 (use 768) | Google API | Free tier, counts toward quota | Free-tier data-use terms | Alternative behind the Embedder interface |
| sentence-transformers (PyTorch) | varies | Local | Free | Local | Works, but a much larger Docker image |

Changing the embedding model changes the vector dimension, so it requires a re-ingest (the column is vector(384)). The model name and dimension are stored per chunk to make this safe.

### 2.3 Designing for a future Google ADK integration

The goal is that adopting ADK later means writing adapters, not rewriting logic. Four rules make that possible:

1. **Agents are plain functions with typed contracts:** `run(input: XInput, ctx: AgentContext) -> XOutput`, where both are Pydantic models. No LangGraph imports inside agents/.
2. **Tools are plain, typed, documented Python functions in tools/.** ADK, like the Gemini SDK, can wrap annotated Python functions as tools, so the same function serves Gemini function-calling today and ADK tomorrow.
3. **LangGraph lives only in orchestration/.** Nodes are 5-line adapters that read state, call an agent function and write state. Replacing graph.py with an ADK workflow leaves agents, tools, RAG and DB untouched.
4. **The model sits behind a port.** `LLMGateway.generate_structured(prompt, schema, tools, model_tier)` hides the SDK. ADK uses the same Gemini models, and the gateway's masking and cache remain useful as ADK callbacks.
