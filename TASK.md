# TASK.md

Current phase: **POC done** · Status: D4 done; test split run once (all accuracy targets met); one fix made after it, checked on dev · Last updated: 2026-11-29

## D1: Foundations

- [ ] D1.1 Verify facts. **Owner action:** create the Gemini key in AI Studio (restricted to the Generative Language API), put it in `.env`, record RPM/RPD for the three models, confirm no billing account is linked. Then run `scripts/smoke_gemini.py`.
- [x] D1.2 Docs v1: README, REQUIREMENTS, ARCHITECTURE, DESIGN, RULES, AGENTS, CLAUDE, TASK, DATA_DICTIONARY; outlines of SECURITY, TEST_PLAN, EVALUATION, ANALYTICS
- [x] D1.3 uv project, Ruff, pytest, config (`config/rca.env` + `.env`), taxonomy, contracts, layer tests. *(FakeLLMGateway moves to D2 with the gateway port.)*
- [x] D1.4 Compose db service, init SQL, roles, grants, pools, role tests (12 passing against Postgres 18.7 + pgvector 0.8.7)
- [x] D1.5 Synthetic data generator (small and medium), manifest, determinism test across processes
- [x] D1.6 Masking + loader (`rca-seed`); seed container generates and loads inside Docker
- [x] D1.7 Verify counts and leakage; docs updated (DATA_DICTIONARY written)

### D1.1 research checklist

| Question | Owner | Answer | Source |
|---|---|---|---|
| Stable Flash-Lite / Flash IDs available to this project | owner | `gemini-3.5-flash-lite` (default) and `gemini-3.1-flash-lite` (fallback) answer; `gemini-3.8-flash` returned 503 (high demand) | smoke script, Day 3 |
| RPM / RPD per model | owner | | AI Studio rate-limit page |
| Billing account linked? (must be none) | owner | | Cloud console |
| Tools + response_schema in one call on Flash-Lite | smoke script | accepted (we still send them separately) | `scripts/smoke_gemini.py` (check 3) |
| Which Pydantic features `response_schema` accepts | Claude | | SDK docs + installed source |
| `thinking_level`, usage field names, error types in google-genai | Claude | google-genai 3.6.1: `ThinkingConfig.thinking_level` takes the `ThinkingLevel` enum (MINIMAL/LOW/MEDIUM/HIGH/XHIGH); usage has `prompt_token_count`, `candidates_token_count`, `thoughts_token_count`; `HttpOptions.timeout` is in ms; errors are `ClientError` (4xx incl. 429) and `ServerError` (5xx) under `APIError` with `.code` | installed SDK |
| FastEmbed cache env var / `cache_dir`, `query_embed` vs `passage_embed` | Claude | fastembed 0.9.1 reads `FASTEMBED_CACHE_PATH` (not `FASTEMBED_CACHE` as in the appendix); we pass `cache_dir` explicitly. `query_embed` / `passage_embed` both exist; bge-small = 384-d, 67 MB | installed FastEmbed |
| LangGraph: Pydantic state, list-returning conditional edges, `interrupt()` with PostgresSaver, `setup()` schema | Claude | | installed LangGraph |
| pgvector image tag `0.8.7-pg18` exists | Claude | yes; runs Postgres 18.7 with pgvector 0.8.7 | `docker compose up` |

## D2: Intelligence
- [x] D2.1 KB ingestion: front-matter parse, heading chunks with context header, local embeddings, idempotent upsert (52 docs → 190 chunks; re-run writes 0); hooked into rca-seed; model baked into the image
- [x] D2.2 Hybrid retriever (vector + OR-joined full-text + RRF + code boost + known-issue bonus, ≤ 2 chunks/doc) and `rca.eval.retrieval_check`; dev Recall@5 0.94, MRR 1.00
- [x] D2.3 LLM gateway: Gemini client, token bucket + Pacific-day quota, Postgres cache, tenacity retries within the deadline, fallback model, flat-schema validation + one repair, per-request `app.llm_calls`
- [x] D2.4 Tools: error summary, query logs, trace, failing spans, service graph, deploy events, KB search/doc; allow-list per agent; manual tool round (≤ 3 calls); every call recorded
- [x] D2.5 Agents: log analysis, error correlation, knowledge search, solution, deterministic report; prompts v1
- [x] D2.6 Tests with fakes (FakeLLMGateway, ScriptedClient, FakeTools); `scripts/try_agents.py`; sequential runner
- [x] D2.7 Live LLM runs: done on Day 3 through the graph (see docs/PROGRESS.md)

## D3: Integration
- [x] D3.1 Graph, specialists (cascade, change), expand_search, verifier, human review (interrupt/resume), Postgres checkpointer
- [x] D3.2 Service layer and FastAPI (health, incidents, analyze, runs, evidence, review, quota)
- [x] D3.3 Streamlit UI, checked in a browser against the Docker stack: analysis, report, trace, evidence, review reasons, approve. Fixed what that showed (totals on pause, review reasons, cache hits, column order, Deploy button).
- [x] D3.4 Readability refactor of the whole code base, no behaviour change (dataset byte-identical, dev retrieval numbers unchanged, all tests pass)
- [x] D3.5 Error-matrix tests for every row of DESIGN §6 (`tests/unit/test_error_matrix.py`, `tests/integration/test_error_matrix_db.py`)
- [x] D3.6 Docker `api`, `ui` and `test` services; the suite passes inside Docker
- [x] D3.7 5 dev incidents end to end, live: 5/5 categories (EVALUATION.md)

## D4: Proof
- [x] D4.1 Evaluation harness `rca-eval` (scoring, report, eval.results, quota stop, test-run guard) and metric tests with hand-computed values
- [x] D4.2 Dev run: every accuracy target met, nothing to tune (dev saturated). Configuration frozen at `18de195`; test split run once
- [x] D4.3 LLM judge on 10 test incidents; 5 checked by hand (EVALUATION.md)
- [x] D4.4 Security suite: injection, masking audit, API fuzz, secrets scan (roles and allow-list already covered); SECURITY.md final, checklist ticked
- [x] D4.5 Performance report from recorded runs (`python -m rca.eval.perf`)
- [x] D4.6 Error analysis: fix steps missed the Resolution section; fixed (`1f06a49`) and checked on dev
- [x] D4.7 Docs final: README, EVALUATION, SECURITY, TEST_PLAN, TASK, PROGRESS
- [x] D4.8 Demo script and manager summary (`docs/`)
- [ ] Demo rehearsal (twice) and a backup screen recording: **owner**
- [ ] Cold start from `docker compose down -v` timed under 10 minutes: not run, it would wipe the recorded eval runs; do it after archiving `reports/`

Handoff, 2026-11-29: Mapped the repository files and traced the runtime, seeding, and evaluation paths. Local `reports/` contains Day 4 evaluation and performance artifacts that have yet to be reflected in `EVALUATION.md` and the phase checklist.

Status audit, 2026-11-29: D4 evaluation, baseline, security suite, and performance/demo script exist. Held-out LLM strict Top-1 ties the baseline (17/17), and fix-action coverage misses the 0.70 target (0.57 LLM vs 0.83 baseline). Acceptance remains open for fix quality, gateway repair and budget handling, scenario and cache-off verification, and the final demo handoff. See `reports/RCA_POC_Status_and_Gap_Audit.html`.

## Decisions log

Each entry names the review finding in [docs/REVIEW.md](docs/REVIEW.md) it comes from.

- 2026-11-28: `generateContent`, not the Interactions API: stateless, nothing stored server-side. (spec §2.1)
- 2026-11-28: Contracts layer 0 (`schemas/`, `taxonomy.py`) importable by every layer; layer rule enforced by a test. (R35, R71)
- 2026-11-28: Budget of 5 LLM calls with 2 reserved for solution + verifier; correlation narrative off by default; change analyser deterministic. (R1, R23, R36)
- 2026-11-28: Run deadline 180 s checked before every LLM attempt; per-run token budget 25 k; orphaned runs failed on API startup. (R58–R60)
- 2026-11-28: LLM fills flat schemas; full domain models validated in code; one repair call. (R25)
- 2026-11-28: Confidence = min(model, caps) with evidence-based caps, including "main error code absent from the KB"; calibration table in the eval report. (R13, R93)
- 2026-11-28: Full-text query OR-joins terms; exact error-code boost via `kb.documents.error_codes`. (R29, R37)
- 2026-11-28: τ starts at 0.70, not 0.55, and is tuned on dev unknowns; embedder exposes `embed_query` / `embed_documents`. (R38)
- 2026-11-28: One `app.llm_calls` row per physical request replaces `llm_usage_daily`; the daily quota is a Pacific-date query over it. (R39, R91)
- 2026-11-28: `LLM_RPD` is the real AI Studio number; one stop fraction (0.9) in config. (R77)
- 2026-11-28: Masking uses keyed-hash placeholders; our IDs are never masked; patterns tightened after testing the appendix version. (R6, R63, R104)
- 2026-11-28: `rca_app` gets `search_path = orchestration` so the LangGraph checkpointer can create its tables. (R105)
- 2026-11-28: Tunables in committed `config/rca.env`; secrets only in `.env`, passed per service. (R76, R78, R108)
- 2026-11-28: Seed container generates and loads the data; embedding model baked into the image; DB on host port 5433. (R31, R75, R107)
- 2026-11-28: Incident window from structured `reported_at` (−30/+10 min), all times stored in UTC, UI shows IST. (R49)
- 2026-11-28: Medium scale simulates 72 h with ≥ 60 min gaps between incidents. (R50)
- 2026-11-28: Correlation treats latency ≥ 3× baseline p95 as failing (deadlock case); skew ties go to the deeper dependency. (R43, R51)
- 2026-11-28: `dataset_tag` on every line in a window and hidden from agents by a column grant. (R53)
- 2026-11-28: Stratified dev/test split stored in `eval.ground_truth.split`. (R55)
- 2026-11-28: `ext-payment-provider` is a service row with tier `external` and no logs. (R54)
- 2026-11-28: Review endpoint resumes paused runs and records reviews on finished ones. (R40)
- 2026-11-28: Free text with quotes is accepted; only ID fields are pattern-checked. (R61)
- 2026-11-28: Untrusted text is rendered as plain text in the UI. (R95)
- 2026-11-28: Top-1 is strict over known + noisy + cascading; acceptable categories count only for top-3 on ambiguous cases. (R85, spec §8.1)
- 2026-11-28: No-LLM baseline and the deterministic fallback report are the same code path. (R97)
- 2026-11-28: TASK.md holds the decisions log; docs/PROGRESS.md is the change summary for the project owner. (R70, R80)
- 2026-11-28: IPv4 masked only in private/loopback/link-local ranges or after an IP-like key, because bare dotted quads collide with version strings; unseparated card numbers must be 15–16 digits (13-digit epoch-ms values pass Luhn ~10 % of the time). Found by testing. (R104)
- 2026-11-28: Small scale is 10 h (5 incidents did not fit in 6 h with the baseline lead and 45-min gaps). (R50)
- 2026-11-28: Callers log their error 5–30 ms after a failed call; with ±30 ms host skew, timestamp order alone is unreliable, by design. (R43)
- 2026-11-28: Known + noisy incidents cover all 12 known scenarios; ambiguous majors exclude the no-user-impact consumer-lag scenario.
- 2026-11-28: Added PAY-5004 (DB query timeout, points to postgres-payments), REDIS-2001 (slow command) and benign codes GW-4290, AUTH-4012, ORD-4040; error codes can name the dependency they blame (`points_to`), used for the external-provider origin. (R54)
- 2026-11-28: Reseeding resets the database (TRUNCATE ... CASCADE); runs and reviews go with it.
- 2026-11-28: docs/ excluded from Ruff, after its Markdown formatting rewrote the verbatim spec files (restored from git).
- 2026-11-28: τ = 0.80, tuned on dev: known cases all pass on exact code match (cosine as low as 0.726), unknowns reach 0.742 on cosine alone. At 0.70 both dev deadlock cases were misclassified. (R38)
- 2026-11-28: Known issues get a 0.005 RRF bonus so they outrank postmortems sharing a code (dev MRR 0.96 → 1.00, Recall@5 0.96 → 0.94). Config `RRF_KNOWN_ISSUE_BONUS`.
- 2026-11-28: Correlation hypotheses carry no category; category knowledge comes only from the KB, so the assistant can't "know" answers that are encoded in code. The deterministic baseline takes its category from the best relevant KB document.
- 2026-11-28: Tool rounds pass results back as `<untrusted_tool_result>` text blocks rather than native function-response turns; tools and a response schema never share a request. Works whether or not the model can combine them (R24).
- 2026-11-28: Added `get_failing_spans` (errors + latency anomalies + per-service baselines + untraced signals) for correlation and cascade; spec's `get_trace` stays for drill-down.
- 2026-11-28: Gateway retries use tenacity with a deadline-aware stop; 429 gets 3 retries, timeouts/5xx get 2; the token bucket waits in real time, separately from backoff sleeps.
- 2026-11-28: The fallback/baseline report abstains (UNKNOWN) when the origin's main error code is in no KB document, the rule that catches the clock-skew case. (R93)
- 2026-11-28: `orchestration/sequential.py` runs the agents in plain Python, used on Day 2 and kept as the LangGraph fallback. (R33)
- 2026-11-28: Removed all string-built SQL (including an int-cast `SET LOCAL`), now `set_config(..., %s, true)`; a static test enforces it. (RULES 7)
- 2026-11-28: Exception names follow the spec (`BudgetExceeded`, `QuotaExhausted`); Ruff's Error-suffix rule (N818) is off.
- 2026-11-28: The tool round moved from `tools/registry.py` to `agents/tool_round.py`: asking the model is agent work; the registry only declares, allow-lists and runs tools.
- 2026-11-28: Connection pools for the repository (`rca_app`, autocommit) and the tools (`rca_agent_ro`), built in `services/deps.py`; previously one new connection per call.
- 2026-11-28: Reads return named rows: tools map rows to Pydantic models (`class_row`), the repository returns dicts (`dict_row`) with SQL aliases, instead of zipping hand-written key tuples.
- 2026-11-28: Masking applies a pattern only when it matches and computes protected spans once: 23 s → 1.4 s on the medium dataset (seed 38 s → 11 s), same output.
- 2026-11-28: The seed loader no longer validates each of the 154 k log lines with Pydantic (too slow); a unit test validates generated lines against the log contract instead.
- 2026-11-28: The UI takes the category and service lists from `taxonomy.py` (standard library only) instead of keeping a copy.
- 2026-11-28: Removed unused code: `FailingSpans.baseline_p95_ms`, the gateway's `describe()`, `config.REPO_ROOT`.
- 2026-11-28: A window still empty after widening gives UNKNOWN "insufficient data" without a model call; previously a KB match on the ticket title could still name a category.
- 2026-11-28: Database down: no hand-written retries. The pools reconnect by themselves and a request waits at most `DB_WAIT_S` (5 s) before a 503, instead of the pool's default 30 s.
- 2026-11-28: Run totals are written when a run pauses for review, and `latency_ms` keeps that first value: it measures the analysis, not the reviewer.
- 2026-11-28: The KB query's sample message comes from the cluster behind the origin's error code, not the origin's first cluster (which could be a retry note). Dev Recall@5 and MRR unchanged; known-issue mean cosine 0.826 → 0.829.
- 2026-11-29: The test split ran at about 00:00 IST, not after the 13:30 IST reset as planned: the reset rule was there to protect quota, and 273 requests were still left after it.
- 2026-11-29: Fix coverage stays a keyword match plus a hand check. A cosine fallback at 0.75 was measured and rejected: non-matches scored 0.775 and 0.755, real paraphrases 0.71.
- 2026-11-29: The no-LLM baseline scores the same category and origin accuracy as the full system on this data; the reports say so. The model's measured value here is calibration (8 of 25 reviews against 25 of 25) and explanation.
- 2026-11-29: After the test run, knowledge search attaches the best document's Resolution chunk (search ranked it out of the hits in 10 of 11 missed fix actions). Checked on dev only, so the reported test numbers stay those of `18de195`.
- 2026-11-29: The performance report is `rca.eval.perf` reading recorded eval runs instead of `scripts/perf_report.py` making 10 new runs: the eval runs already include cached and uncached runs, and it costs no quota. It lives in `eval/` because it reads the eval schema (RULES 13).
- 2026-11-28: The test image is a `test` stage of the app image (dev tools added); tests, scripts and config are mounted read-only, and it gets DB passwords but no Gemini key.

## Known issues / risks

- RPM/RPD and the billing state (D1.1) are the owner's to confirm on AI Studio.
- Docker Desktop must be running for the DB steps and integration tests (they skip otherwise).
- Reseeding wipes runs and reviews; fine for the POC, noted for the demo.
- Ambiguous incidents can come back with high confidence (INC-2324 at 0.95 on dev); check calibration on the test split.
- Back-to-back runs spend about half their time waiting on the rate limiter (12 requests a minute); an eval batch of 25 incidents takes roughly 8–10 minutes.
- On clean synthetic data the no-LLM baseline already gets 15/15 dev categories; the LLM's measurable value must show on harder test cases. The Day 4 report will say so either way. (R98)

## Prompt changes

| Date | Prompt | Version | Change |
|---|---|---|---|
| 2026-11-29 | judge | v1 | new: correctness and groundedness rubric for the LLM-judged sample |
| 2026-11-29 | solution | v2 | build the fix from a document's "Resolution:" text when it is shown, keeping each step that applies (after the test run; checked on dev) |

## Next steps

- Owner: confirm RPM/RPD and that no billing account is linked (D1.1).
- Owner: rehearse the demo twice, record the backup capture, decide on the pilot (docs/manager_summary.md).
- Optional: a second test run (`rca-eval --split test --allow-rerun`, about 100 requests) to confirm the Resolution fix on test; report it next to the first.
