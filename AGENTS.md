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
docker compose --profile test run --rm test          # the same suite inside Docker
uv run ruff check . ; uv run ruff format --check .
uv run mypy                                          # types in services/ and api/; GitHub fails on an error
docker compose up -d api ui                          # API :8000, UI http://127.0.0.1:8501
uv run rca-eval --split dev [--limit 3] [--no-llm]    # evaluation; the test split runs once
uv run python -m rca.eval.regression [--mode live]   # compare with the accepted baseline; live after a prompt or model change
uv run python -m rca.eval.perf --eval-run <id>       # latency and token report for an eval run
uv run uvicorn rca.api.main:app --reload             # or: API on the host
uv run streamlit run src/rca/ui/app.py               # or: UI on the host (modules in src/rca/ui/)
uv run rca-user make-lead <username>                 # make a registered account a lead
```

Definition of done for any task: code and tests pass, Ruff and mypy are clean, and TASK.md is updated.

## Project context (paste into chat-based assistants)

```
### PROJECT CONTEXT: RCA Assistant POC
A local, multi-agent root cause analysis assistant. Given an incident it analyses logs, correlates errors
across services, retrieves known issues / postmortems / runbooks (hybrid RAG), and returns a probable
root cause (category, origin service, confidence, cited evidence) plus a fix with verification steps.
A human approves or corrects. Synthetic data only, except masked real data in the separate copy
(config/real.env) with Gemini off.

STACK (fixed; ask before adding anything): Python 3.12 · uv · google-genai (generateContent, Pydantic
response_schema, thinking_level; never temperature/top_p) · LangGraph 1.x + langgraph-checkpoint-postgres
(imports only in src/rca/orchestration/) · PostgreSQL 18 + pgvector 0.8.x (HNSW cosine) + full-text
search · FastEmbed BAAI/bge-small-en-v1.5 (384-d, query_embed / passage_embed) · psycopg 3 + psycopg_pool
+ pgvector · FastAPI · Streamlit (calls the API only) · Pydantic v2 + pydantic-settings · tenacity ·
pytest · Ruff · mypy · Docker Compose (db, api, ui; profiles seed, import, test).

RULES:
1. Layers: contracts (schemas/, taxonomy.py) importable everywhere; otherwise interface → application →
   domain → capabilities → infrastructure, never upward (tested).
2. Agents are run(inp, ctx) -> Model; they share RCAState only; each writes one output field plus the
   shared budget / activated_agents / errors.
3. All LLM calls go through LLMGateway.generate_structured: masking, injection quarantine, token-bucket +
   daily quota (Pacific day), Postgres cache, retries within the run deadline, fallback model,
   optional backup provider (Groq, off by default), flat schema + Pydantic validation +
   one repair, per-call record in app.llm_calls.
4. Tools: typed, read-only, allow-listed per agent; manual function calling; ≤ 3 tool calls per turn.
   The LLM never writes SQL; SQL is parameterised only.
5. DB roles: rca_owner (init/seed), rca_app (API; search_path=orchestration for the checkpointer),
   rca_agent_ro (tools; SELECT only, no dataset_tag, 5 s), rca_eval (eval schema). App code never reads eval.
6. Per run: ≤ 5 LLM calls (2 reserved for solution + verifier; the web search has one of its own
   on top), ≤ 18 k tokens, ≤ 2 searches,
   ≤ 1 regeneration, recursion_limit 25, 180 s deadline; ≤ 8 k input tokens per prompt.
   Deterministic fallback report when the LLM is unavailable.
7. Logs, KB and incident text are untrusted: <untrusted_*> tags, quarantine, plain-text rendering in UI.
8. Masking uses keyed-hash placeholders (<EMAIL_3fa2c1>), at ingestion and before every LLM call;
   never masks our own IDs (log:, kb:, chg:, INC-).
9. The assistant never executes fixes.

WORKFLOW: intake_guard → log_analysis → error_correlation → [cascade_analyzer / change_analyzer when
triggers fire] → knowledge_search (vector top-20 + OR'd FTS top-20 → RRF k=60 + error-code boost;
relevance = exact code match or cosine ≥ τ = 0.80 (tuned on dev); known issues get a small
tie-break bonus; expand_search once, straight to the solution, relevant only on a code match) →
solution → verifier (cited IDs ⊆ retrieved IDs; regenerate once if a call is left, else needs_human)
→ web_search if the cause is UNKNOWN, nothing matched or the code is undocumented (demo runs only;
  its suggestion is stored beside the report and never changes it)
→ human_review via interrupt() if confidence < 0.6, UNKNOWN, needs_human, fact check skipped,
  a backup-provider report, origin differs from correlation, SEV1, busy window cut short, no single
  origin (pattern unclear or multiple_independent) or competing evidence (a change on another failing
service, or a fault outside the failure chain) → finalize.

SERVICES and error codes come from the catalog file (RCA_CATALOG, default src/rca/catalogs/demo.toml), read once by taxonomy.py.
TAXONOMY: DB_POOL_EXHAUSTION, CACHE_TIMEOUT, TLS_CERT_EXPIRED, BAD_CONFIG_DEPLOY, THIRD_PARTY_TIMEOUT,
MQ_CONSUMER_LAG, DISK_FULL, MEMORY_LEAK_OOM, DNS_FAILURE, UPSTREAM_RATE_LIMIT, AUTH_KEY_MISMATCH,
DB_MIGRATION_LOCK, ADDRESS_POOL_EXHAUSTED, CREDENTIAL_ATTACK, UNKNOWN.
SERVICES, IT (the demo): vpn-gateway, wifi-controller, web-proxy, mail-gateway, file-server,
print-server, sso-idp, radius-server, mfa-service, firewall, endpoint-mgmt, directory-service,
dns-resolver, dhcp-server; external: isp-uplink, ext-mail-relay, ext-mfa-provider.
SERVICES, shop (DOMAIN=shop): api-gateway, auth-service, order-service, payment-service,
inventory-service, notification-service, redis-cache, postgres-payments, kafka-broker; external:
ext-payment-provider.

The repo docs (RULES, ARCHITECTURE, DESIGN, AGENTS, DATA_DICTIONARY, TASK) are authoritative.
End each answer with: files changed, commands to run, how to verify, a TASK.md update, what is left.
### END PROJECT CONTEXT
```

## Agent catalogue

| Agent | Writes | Tools | LLM calls | Runs when |
|---|---|---|---|---|
| intake_guard (node) | `incident` | none | 0 | always |
| log_analysis | `log_findings` | get_error_summary, query_logs | 1 to 2 (low) | always |
| error_correlation | `correlation` | get_failing_spans, get_deploy_events | 0 | always |
| cascade_analyzer | `cascade` | get_service_graph | 0 | cascade pattern |
| change_analyzer | `change` | get_deploy_events | 0 | change ≤ 30 min before first error on a suspected service |
| knowledge_search | `knowledge` | search_kb, get_kb_doc | 0 | always |
| expand_search (node) | `knowledge` | search_kb | 0 to 1 (low) | not relevant, first attempt |
| solution | `report` | none | 1 (medium), +1 on regeneration | always |
| verifier | `verification` | none | 0 to 1 (low) | always; LLM part only if the model wrote the report (UNKNOWN included) and budget left |
| web_search (node, agent `web_solution`) | `web_suggestion` | none (Tavily, one search) | 0 to 1 (low), on top of the five | cause UNKNOWN, no known problem matches, or the starting code is in no document; only on the way to review, in the demo, with a Tavily key |
| human_review (node) | `review` | none | 0 | confidence < 0.6, UNKNOWN, needs_human, fact check skipped on a model report, backup AI provider worked on the report, origin differs from correlation, SEV1, no single origin, competing evidence, busy window cut short (a log tool hit its row cap), errors already present at the earliest logs read |

The Tools column lists what an agent calls. What it may call is the allow-list, `TOOLS_BY_AGENT` in `tools/registry.py`.

Budget reservation: an optional call (log-analysis tool round, expand rewrite) runs only if 2 calls remain for solution and verifier afterwards.

### Per-agent specs

Every agent in the catalogue is built. Each module's docstring says what the agent decides and how. Shared pieces: `agents/context.py` (`AgentContext`, the agent's ports and LLM allowance), `agents/tool_round.py` (one manual tool round), `log_analysis.digest` / `incident_block` (prompt blocks reused by later agents), and `taxonomy.parse_service` / `parse_category` / `blamed_dependency` (turning model or log strings into enums).

#### log_analysis (`agents/log_analysis.py`)
- Purpose: what the logs in the window say: clusters by (service, level, error code), first/last seen, latency shifts (window p95 ≥ 2× baseline p95), injection flags.
- Reads: `incident`. Writes: `LogFindings` (`schemas/findings.py`).
- Tools: `get_error_summary(start, end, window_only?)`, `query_logs(service, start, end, level?, error_code?, limit ≤ 200)`; window ≤ 6 h. The summary also counts the lines added to the incident with a time outside the window, unless `window_only` (the look-back uses it).
- LLM: up to 2 calls (low thinking): one tool round (`agents/tool_round.py`) in which the model may request up to 3 `query_logs` calls (taken only if the summary call is still affordable afterwards), then `LogObservationsLLM` (observations, suspected services, specialist hint). Prompt `llm/prompts/log_analysis.md`.
- Without the LLM: SQL clusters with benign codes dropped, injection lines quarantined and counted, suspected services ordered by first failure. At most 15 clusters are kept, the earliest and the loudest; leaving any out sets `truncated`, which sends the run to review. An empty window is widened once (±30 min). If a non-benign error code repeats (≥ 3 lines) in the window's first 10 minutes, the start moves back 30 min at a time until it is quiet, at most 6 h in all; a fault still under way there sets `started_earlier`, which sends the run to review.
- Tests: `tests/unit/test_agents.py`.

#### error_correlation (`agents/correlation.py`)
- Purpose: find the origin. For each failing request, the earliest failing span: an error at its timestamp, or a slow span (≥ 3× its service's baseline p95, ≥ 100 ms) at `start + 3 × p95`. Spans within the 50 ms skew tolerance tie, and the deeper dependency wins. The most common first failure is the origin. With no failing request at all, the loudest coded, non-benign error names the origin (consumer lag); uncoded warnings never do, so a quiet window has no origin. Blame then moves to a dependency that can't log for itself (external provider via `taxonomy.blamed_dependency`, the error catalogue's `points_to`; a pod whose own signals have no trace, e.g. OOM kills, when most callers name it in their message as "call to X" or "upstream X").
- Reads: `log_findings` (its window). Writes: `CorrelationReport` (origin, share, pattern, timeline with `log:` refs, ≤ 3 hypotheses).
- Tools: `get_failing_spans`, and `get_deploy_events` to see if the change analyser should run. LLM: none.
- Deliberately does not assign categories: hypotheses carry `UNKNOWN`. Category knowledge comes only from the knowledge base.
- Tests: `tests/unit/test_correlation.py` (TC-02, skew, latency, blame, external, multiple, untraced).

#### knowledge_search (`agents/knowledge_search.py`)
- Purpose: retrieve evidence. The query is built in code: the origin's main error code first, then other non-benign codes, the origin service, its sample message, a high-relevance change type, and the ticket title.
- Reads: `incident`, `log_findings`, `correlation`, and `change` when the change analyser ran. Writes: `KnowledgeResult` (≤ 5 hits with `kb:` IDs, `relevant`, `top_cosine`, `origin_code`, `origin_code_known`).
- Tools: `search_kb`, `get_kb_doc`. LLM: none. `expand` (the `expand_search` node) asks for one query rewrite if the budget allows, otherwise adds the origin's dependencies and failure synonyms to the query.
- Origin code: the origin's first coded error; for an origin that cannot log, the code another service uses to blame it (PAY-5041 for the external provider).
- Relevant = an exact error-code match, or top cosine ≥ τ (0.80, tuned on dev). After `expand`, only an exact code match counts: the added words can lift a document over τ by themselves (a cache-timeout document reached 0.804 for the dev unknowns). The expanded result goes straight to the solution.

#### solution (`agents/solution.py`)
- Purpose: the root-cause report. One call (medium thinking) fills `RootCauseDraftLLM`. Code maps it onto `RootCauseReport`: unknown categories become UNKNOWN, unknown services fall back to the correlation origin, values are clamped, escalation defaults to the origin's owning team. Then the confidence caps apply.
- Prompt: `llm/prompts/solution.md`. Lists the categories, the services and owners, and the exact **citable references**. Each fix step has an action, where, how, check, risk and the `kb:` reference it came from; when a document's Resolution is shown, its steps and their Where/How/Check text come first. A fix step's source must be a chunk the model was shown, or it is dropped.
- Without the LLM, or on any LLM failure: the deterministic report.

#### cascade_analyzer (`agents/cascade.py`)
- Purpose: how the failure spread. From the origin it climbs to the callers that also failed, earliest first, giving the chain (origin first, edge last) and the blast radius.
- Tools: `get_service_graph`. LLM: none. Non-critical: a failure is recorded and the run continues.

#### change_analyzer (`agents/change.py`)
- Purpose: was a deploy or config change involved? Changes on the suspected services between `CHANGE_LOOKBACK_MIN` before the first error and the first error. A change on the origin is high relevance; others are listed as low so a red herring is visibly ruled out.
- Tools: `get_deploy_events`. LLM: none.

#### verifier (`agents/verifier.py`)
- Always, in code: every cited ID was shown to the solution in this run; a named category cites at least one valid reference; the category is grounded (a retrieved, relevant KB document carries it).
- LLM (0 to 1, low): which summary or reasoning sentences, and which fix steps without a document source, the evidence doesn't support. Only for a report the model wrote, UNKNOWN included, and when the budget allows.
- Verdict: `revise` (one regeneration with feedback), `needs_human` or `ok`. A claim the model names as unsupported counts even if its own verdict says "supported". If the model does not support the report but names no claim or step, the verdict is `needs_human`. `apply_verification` removes invalid refs, demotes an ungrounded category to UNKNOWN (keeping it as an alternative) and caps confidence.

#### fallback (`agents/fallback.py`): the deterministic report and the `--no-llm` baseline
- Category from the best relevant KB document (preferring an exact code match); UNKNOWN if none is relevant or the origin's main code is in no document. Origin from correlation. Fix steps from that document's Resolution section, with the Where/How/Check of each step and the Resolution chunk as their source. Cites the KB chunk and the origin's first log line, or, for an origin that logs nothing, the line that blames it. Confidence 0.4 (0.2 when UNKNOWN). Always needs review.
- Tools: `get_kb_doc`.

#### Running them

`uv run python scripts/try_agents.py --first 3 [--no-llm]` runs the four agents in order (`orchestration/sequential.py`, which is also the plain-Python fallback for the graph) and prints each agent's output.
