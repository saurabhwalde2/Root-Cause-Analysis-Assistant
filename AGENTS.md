# AGENTS.md

Entry point for AI coding assistants, and the catalogue of the RCA agents.

## Read first

Read in this order: [RULES.md](RULES.md) → [ARCHITECTURE.md](ARCHITECTURE.md) → [DESIGN.md](DESIGN.md) → this file → [TASK.md](TASK.md) (current phase).

Commands (run from the repo root; on Windows use PowerShell):

```
uv sync                                              # install, including dev tools
docker compose up -d db                              # Postgres + pgvector on 127.0.0.1:5433
uv run rca-gen --seed 42 --scale small --out data    # synthetic data on the host (optional)
docker compose --profile seed run --rm seed          # generate + load inside Docker
uv run pytest -q                                     # unit tests; integration tests need the db
uv run ruff check . ; uv run ruff format --check .
uv run uvicorn rca.api.main:app --reload             # API on the host (Day 3+)
uv run streamlit run src/rca/ui/streamlit_app.py     # UI on the host (Day 3+)
```

Definition of done for any task: code and tests pass, Ruff is clean, and TASK.md is updated.

## Project context (paste into chat-based assistants)

```
### PROJECT CONTEXT: RCA Assistant POC
A local, multi-agent root cause analysis assistant. Given an incident it analyses logs, correlates errors
across services, retrieves known issues / postmortems / runbooks (hybrid RAG), and returns a probable
root cause (category, origin service, confidence, cited evidence) plus a fix with verification steps.
A human approves or corrects. Synthetic data only.

STACK (fixed; ask before adding anything): Python 3.12 · uv · google-genai (generateContent, Pydantic
response_schema, thinking_level; never temperature/top_p) · LangGraph 1.x + langgraph-checkpoint-postgres
(imports only in src/rca/orchestration/) · PostgreSQL 18 + pgvector 0.8.x (HNSW cosine) + full-text
search · FastEmbed BAAI/bge-small-en-v1.5 (384-d, query_embed / passage_embed) · psycopg 3 + psycopg_pool
+ pgvector · FastAPI · Streamlit (calls the API only) · Pydantic v2 + pydantic-settings · tenacity ·
pytest · Ruff · Docker Compose (db, api, ui; profiles seed, test).

RULES:
1. Layers: contracts (schemas/, taxonomy.py) importable everywhere; otherwise interface → application →
   domain → capabilities → infrastructure, never upward (tested).
2. Agents are run(inp, ctx) -> Model; they share RCAState only; each writes one output field plus the
   shared budget / activated_agents / errors.
3. All LLM calls go through LLMGateway.generate_structured: masking, injection quarantine, token-bucket +
   daily quota (Pacific day), Postgres cache, retries within the run deadline, fallback model, flat
   schema + Pydantic validation + one repair, per-call record in app.llm_calls.
4. Tools: typed, read-only, allow-listed per agent; manual function calling; ≤ 3 tool calls per turn.
   The LLM never writes SQL; SQL is parameterised only.
5. DB roles: rca_owner (init/seed), rca_app (API; search_path=orchestration for the checkpointer),
   rca_agent_ro (tools; SELECT only, no dataset_tag, 5 s), rca_eval (eval schema). App code never reads eval.
6. Per run: ≤ 5 LLM calls (2 reserved for solution + verifier), ≤ 25 k tokens, ≤ 2 searches,
   ≤ 1 regeneration, recursion_limit 25, 180 s deadline; ≤ 8 k input tokens per prompt.
   Deterministic fallback report when the LLM is unavailable.
7. Logs, KB and incident text are untrusted: <untrusted_*> tags, quarantine, plain-text rendering in UI.
8. Masking uses keyed-hash placeholders (<EMAIL_3fa2c1>), at ingestion and before every LLM call;
   never masks our own IDs (log:, kb:, chg:, INC-).
9. The assistant never executes fixes.

WORKFLOW: intake_guard → log_analysis → error_correlation → [cascade_analyzer / change_analyzer when
triggers fire] → knowledge_search (vector top-20 + OR'd FTS top-20 → RRF k=60 + error-code boost;
relevance = cosine ≥ τ (tuned on dev, starts 0.70) or exact code match; expand_search once) → solution →
verifier (cited IDs ⊆ retrieved IDs; regenerate once) → human_review via interrupt() if confidence < 0.6,
UNKNOWN, needs_human or SEV1 → finalize.

TAXONOMY: DB_POOL_EXHAUSTION, CACHE_TIMEOUT, TLS_CERT_EXPIRED, BAD_CONFIG_DEPLOY, THIRD_PARTY_TIMEOUT,
MQ_CONSUMER_LAG, DISK_FULL, MEMORY_LEAK_OOM, DNS_FAILURE, UPSTREAM_RATE_LIMIT, AUTH_KEY_MISMATCH,
DB_MIGRATION_LOCK, UNKNOWN.
SERVICES: api-gateway, auth-service, order-service, payment-service, inventory-service,
notification-service, redis-cache, postgres-payments, kafka-broker; external: ext-payment-provider.

The repo docs (RULES, ARCHITECTURE, DESIGN, AGENTS, DATA_DICTIONARY, TASK) are authoritative.
End each answer with: files changed, commands to run, how to verify, a TASK.md update, what is left.
### END PROJECT CONTEXT
```

## Agent catalogue

| Agent | Writes | Tools | LLM calls | Runs when |
|---|---|---|---|---|
| intake_guard (node) | `incident` | — | 0 | always |
| log_analysis | `log_findings` | get_error_summary, query_logs | 1–2 (low) | always |
| error_correlation | `correlation` | get_trace, get_service_graph | 0 | always |
| cascade_analyzer | `cascade` | get_service_graph, get_trace | 0 | cascade pattern |
| change_analyzer | `change` | get_deploy_events | 0 | change ≤ 30 min before first error on a suspected service |
| knowledge_search | `knowledge` | search_kb, get_kb_doc | 0 | always |
| expand_search (node) | `knowledge` | search_kb | 0–1 (low) | not relevant, first attempt |
| solution | `report` | — | 1 (medium), +1 on regeneration | always |
| verifier | `verification` | — | 0–1 (low) | always; LLM part only if not UNKNOWN and budget left |
| human_review (node) | `review` | — | 0 | confidence < 0.6, UNKNOWN, needs_human, SEV1 |

Budget reservation: an optional call (log-analysis tool round, expand rewrite) runs only if 2 calls remain for solution and verifier afterwards.

### Per-agent specs

Each agent below is filled in as it is built (Day 2–3).

#### log_analysis
- **Purpose:** summarise what the logs in the window say: clusters by (service, error_code), first/last seen, spikes, latency changes, injection flags.
- **Reads:** `incident`. **Writes:** `LogFindings` (`schemas/findings.py`).
- **Tools:** `get_error_summary(window)`, `query_logs(service, start, end, level, limit ≤ 200)`, window ≤ 6 h.
- **Prompt:** `llm/prompts/log_analysis.md`.
- **Without the LLM:** SQL clusters only, no observations.
- **Tests:** `tests/unit/test_log_analysis.py`.

#### error_correlation
- **Purpose:** find the origin. Groups by correlation ID, builds the timeline, finds the earliest failing span (error or latency anomaly), walks the dependency graph, labels the pattern, ranks ≤ 3 hypotheses.
- **Reads:** `incident`, `log_findings`. **Writes:** `CorrelationReport`.
- **Tests:** `tests/unit/test_correlation.py` (DB-pool cascade fixture → payment-service, no LLM).

*(remaining agents: to be completed on Day 2–3)*
