# Source doc 07 — §5 Engineering and quality standards

> Received from the user on 2026-11-28. Kept verbatim as the reference input (tables converted to Markdown).

## 5. Engineering and quality standards

POC-MUST items are part of the definition of done. LATER items are written down in SECURITY.md/README.md as the production backlog, but deliberately not built.

| Area | Mandatory POC safeguards (POC-MUST) | Future production improvements (LATER) |
|---|---|---|
| Functionality | The full graph runs end-to-end for all 40 incidents. Every run ends in completed, awaiting_review or failed with a reason, never a hang. Deterministic fallback works with the LLM disabled. | Streaming ingestion, metrics/traces as sources, multi-incident correlation, feedback-driven KB updates. |
| Security: secrets | API key only in .env (git-ignored), loaded through pydantic-settings with SecretStr; never logged; .env.example has placeholders. Restrict the key to the Generative Language API in Google Cloud console. | Secret manager (Vault / GCP Secret Manager), key rotation, per-environment projects. |
| Security: input validation | All API input is a Pydantic model with lengths, patterns (`^INC-\d{4,6}$`), enums (service IDs, severity) and time bounds (window ≤ 6 h). Request body ≤ 64 KB. Unknown fields are rejected (extra="forbid"). | WAF, schema registry, abuse detection. |
| Security: SQL injection | Parameterised queries only (psycopg placeholders). No string-built SQL, no f-strings with values. The LLM never writes SQL. Tools take typed arguments and map them to fixed queries. A Ruff rule (flake8-bandit S608) and a test grep for `f"SELECT` enforce this. | Static analysis in CI (Bandit/Semgrep), DB activity monitoring. |
| Security: prompt injection | Logs and KB text are untrusted. They are wrapped in `<untrusted_*>` tags, and the system prompt says to treat them as data. Suspicious lines are quarantined before prompting. Agents have no write or execute tools, so injection can at worst skew an answer, which the verifier and human review catch. Output is schema-validated, and cited IDs must exist. Five injected log lines in the dataset are tested. | A dedicated injection classifier, canary tokens, red-team suite, output content policies. |
| Security: least privilege | Four DB roles (§3.8). Agent tools use a read-only role with a 5 s statement timeout. Ports bind to 127.0.0.1. Containers run as non-root, and the DB is not exposed beyond localhost. | Network policies, mTLS, row-level security per team, audit log shipping. |
| Security: restricted tools | Per-agent allow-list (TOOLS_BY_AGENT). Function-calling is manual (automatic function calling disabled), so the code checks every requested call against the allow-list and validates its args. Max 3 tool calls per agent turn. Every call is logged in tool_calls with allowed. | Policy engine (OPA), approval gates for any future write action. |
| Privacy | Masking at ingestion and again in the LLM gateway (defence in depth): emails, phone numbers, card-like numbers (Luhn-checked), IPv4/IPv6, JWT/bearer tokens, API-key-like strings. User IDs become HMAC pseudonyms (user_7f3a…), stable within a run. Only minimal digests go to Gemini. Synthetic data only, because of the free-tier data-use terms. Retain run traces 30 days (configurable). | Microsoft Presidio / DLP API, data-processing agreement and paid tier (or self-hosted model) for real logs, data residency review, DPDP Act compliance check. |
| Performance | Targets: p50 ≤ 25 s, p95 ≤ 60 s per analysis on the free tier; retrieval ≤ 300 ms; ≤ 8 k input tokens per prompt; ≤ 25 k tokens per run. Tool queries use indexes ((service_id, ts), correlation_id, error_code). | Async parallel LLM calls, a reranker, partitioned log tables, materialised error summaries. |
| Reliability | Timeouts (LLM 30 s, SQL 5 s, run 180 s). Retries with backoff and jitter. Fallback model. Structured outputs plus a repair attempt. Bounded loops (recursion limit 25). Health checks on db and api. Checkpoints allow resume after review. | Circuit breakers, queue-based workers, SLOs and alerting, chaos tests. |
| Maintainability | Layered modules (§3.2), typed everything, Ruff lint and format, docstrings on public functions, prompts in versioned .md files, config in one Settings class, docs updated per phase (TASK.md). | Architecture decision records, CI pipeline, semantic versioning, dependency bots. |
| Scalability | Agent registry (add a specialist with one file and one entry). LogSource, Embedder and LLMGateway interfaces. KB ingestion is idempotent (sha256). | Horizontal API workers, separate ingestion service, vector index tuning at millions of chunks. |
| Cost efficiency | Free tier only. ≤ 5 LLM calls per run (typically 3–4), Postgres response cache, deterministic code wherever possible, local embeddings, a daily request counter that stops at 90% of RPD. Tokens are recorded per call. | Context caching, Batch API for offline evaluation, a model router by difficulty, budgets per team. |

### 5.1 Security checklist (tick before the demo)

- [ ] `git log -p | grep -i "AIza"` returns nothing; .env is in .gitignore and .dockerignore.
- [ ] `docker compose ps` shows ports bound to 127.0.0.1 only.
- [ ] As rca_agent_ro: INSERT, UPDATE, DELETE and SELECT eval.* all fail with permission errors (tested).
- [ ] As rca_app: `SELECT * FROM eval.ground_truth` fails (tested).
- [ ] Injection test lines are quarantined and the five injected incidents still produce the correct category.
- [ ] The masking test passes: zero raw emails, card numbers, phones or tokens in any recorded LLM payload (LLM_LOG_PAYLOADS=true in tests).
- [ ] An allow-list test: a tool not in the agent's list is rejected and logged with allowed=false.
- [ ] An API fuzz test: oversized body, bad incident ID, unknown field and SQL meta-characters in text all return 422, never 500.
- [ ] Containers run as non-root (`docker compose exec api id` shows a non-zero uid).
- [ ] SECURITY.md states the free-tier data-use terms and "synthetic data only".

### 5.2 Coding standards (summary, full text in RULES.md)

- Python 3.12; type hints on every function signature; mypy optional (run on schemas/, agents/, tools/).
- Pydantic v2 models for every boundary (API, agent I/O, LLM output, tool args, config).
- No global state except settings and connection pools created at startup.
- Functions ≤ 50 lines where practical; modules by responsibility.
- Logging via the stdlib logging with JSON formatting; include run_id; never log secrets or unmasked text.
- Errors: raise domain exceptions (ToolError, LLMError, BudgetExceeded); catch at node boundaries only.
- Tests: each module has unit tests; LLM calls are faked in unit tests; integration tests use the Docker DB.
- Prompts live in llm/prompts/*.md with a version header; any change is logged in TASK.md.
- Commits: small, imperative messages; the phase tag in the message (e.g. `[D2] add hybrid retriever`).
- Ruff: `select = ["E","F","I","B","S","UP","N"]`, line length 100.
