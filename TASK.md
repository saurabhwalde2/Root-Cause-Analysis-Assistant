# TASK.md

Current phase: **POC done** · Status: D4 done; test split run twice. The second run (2026-12-01, commit `36b38d5`) meets every metric target and beats the no-LLM baseline on fix coverage (0.88 vs 0.83, same rule); top-1 ties at 17/17 (spec §8.2 half met). Four workflow bugs fixed, and fix coverage is now scored on the full step · Last updated: 2026-12-01

## D1: Foundations

- [ ] D1.1 Verify facts. **Owner action:** create the Gemini key in AI Studio (restricted to the Generative Language API), put it in `.env`, record RPM/RPD for the two models, confirm no billing account is linked. Then run `scripts/smoke_gemini.py`.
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
| Which Pydantic features `response_schema` accepts | Claude | Sent as `response_json_schema` from `model_json_schema()`. The flat schemas in `schemas/llm.py` (strings, numbers, lists, nested objects, `Literal` enums) are accepted; 98/98 and 61/61 answers were valid first try. Length limits and the full domain models are checked in code after the answer comes back | `gemini_client.py`, live runs |
| `thinking_level`, usage field names, error types in google-genai | Claude | google-genai 3.6.1: `ThinkingConfig.thinking_level` takes the `ThinkingLevel` enum (MINIMAL/LOW/MEDIUM/HIGH/XHIGH); usage has `prompt_token_count`, `candidates_token_count`, `thoughts_token_count`; `HttpOptions.timeout` is in ms; errors are `ClientError` (4xx incl. 429) and `ServerError` (5xx) under `APIError` with `.code` | installed SDK |
| FastEmbed cache env var / `cache_dir`, `query_embed` vs `passage_embed` | Claude | fastembed 0.9.1 reads `FASTEMBED_CACHE_PATH` (not `FASTEMBED_CACHE` as in the appendix); we pass `cache_dir` explicitly. `query_embed` / `passage_embed` both exist; bge-small = 384-d, 67 MB | installed FastEmbed |
| LangGraph: Pydantic state, list-returning conditional edges, `interrupt()` with PostgresSaver, `setup()` schema | Claude | LangGraph 1.2.24: all four work. State is the Pydantic `RCAState`; `select_specialists` returns a list of next nodes; `interrupt()` pauses for review and resumes from the Postgres checkpoint; `PostgresSaver.setup()` creates its tables in the `orchestration` schema | `orchestration/graph.py`, integration tests |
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
- [x] D4.2 Dev run: every metric target met, nothing to tune (dev saturated); top-1 tied the baseline there too. Configuration frozen at `18de195`; test split run once
- [x] D4.3 LLM judge on 10 test incidents; 5 checked by hand (EVALUATION.md)
- [x] D4.4 Security suite: injection, masking audit, API fuzz, secrets scan (roles and allow-list already covered); SECURITY.md final, checklist ticked
- [x] D4.5 Performance report from recorded runs (`python -m rca.eval.perf`)
- [x] D4.6 Error analysis: fix steps missed the Resolution section; fixed (`1f06a49`) and checked on dev
- [x] D4.7 Docs final: README, EVALUATION, SECURITY, TEST_PLAN, TASK, PROGRESS
- [x] D4.8 Demo script and manager summary (`docs/`)
- [ ] Demo rehearsal (twice) and a backup screen recording: **owner**
- [ ] Cold start from `docker compose down -v` timed under 10 minutes: not run yet. It no longer costs anything: the database holds no run worth keeping (re-seeds cleared them) and `reports/` is a host folder that `down -v` does not touch

Handoff, 2026-11-29: Traced the architecture from the Streamlit UI through the API, agent graph, evidence retrieval, and human review. `INC-2058` is a documented example of a third-party timeout cascading through the service chain.

Handoff, 2026-11-29: Mapped the repository files and traced the runtime, seeding, and evaluation paths. Local `reports/` contains Day 4 evaluation and performance artifacts that have yet to be reflected in `EVALUATION.md` and the phase checklist.

Status audit, 2026-11-29: D4 evaluation, baseline, security suite, and performance/demo script exist. Held-out LLM strict Top-1 ties the baseline (17/17), and fix-action coverage misses the 0.70 target (0.57 LLM vs 0.83 baseline). Acceptance remains open for fix quality, gateway repair and budget handling, scenario and cache-off verification, and the final demo handoff. See `reports/RCA_POC_Status_and_Gap_Audit.html`.

Workflow walkthrough, 2026-11-29: Illustrated the current agent graph, including specialist routing, retry loops and human review. The walkthrough uses synthetic incident INC-2058 to show how a provider timeout reaches checkout.

Configuration check, 2026-11-29: Confirmed local settings load a configured Gemini key and Compose has all four database role passwords. Gemini and the local API were unreachable from the verification session, so live key validity and use remain unverified.

Demo walkthrough, 2026-11-29: Confirmed the Streamlit incident form, its creation and analysis flow, and the database bootstrap path. To demo a newly submitted ticket with evidence, use the reported time of a seeded dev incident.

Code review, 2026-11-30: Reviewed the current working tree and recorded remediation priorities. Require human review when verifier revisions cannot run, bind diagnoses and fixes to their evidence, validate masked incidents before creating run rows, make run recovery and review writes idempotent, enforce body and queue limits, enforce provider request and token budgets, mask review comments and KB metadata, preserve long runbook sections, make seed activation atomic, and keep deterministic runs out of LLM evaluation results. Ninety focused tests passed. A static SQL test misclassified an HTTP audit message and Ruff reported five lint violations in the working copy of `scripts/edge_case_audit.py`. Database coverage could not run in the review session. Findings are open. Application code is untouched.

Requirements check, 2026-11-30: The current code implements the four core agents, conditional cascade and change specialists, both RCA outputs, manual tool calling, hybrid RAG, and an evidence-linked report and agent trace. Compose validates, and the repository records a prior Docker demo. A fresh Docker run could not be verified from this session because access to the engine and local health endpoints was denied. Formal acceptance remains open: the frozen test run scored 0.57 against the 0.70 fix-action coverage target and tied the no-LLM baseline on strict Top-1 (17/17). The later retrieval change was checked on dev. Ruff passes for `src/` and `tests/`; the repository-wide lint and format checks flag `scripts/edge_case_audit.py`.

Verification for the requirements check: 61 focused tests passed across the agents, correlation, routing, tools, and RAG. The full suite did not finish in this session, and the database-dependent tests skipped when the database was unreachable.

Synthetic data walkthrough, 2026-11-30: Traced generation from `data_gen/cli.py` through the incident planner, request simulator, and KB writer, and confirmed that seed 42 at small scale generates 15,131 logs, 5 incidents, 8 changes, and 52 KB documents. Verification generated files in a temporary directory. No database load was run.

Seed walkthrough, 2026-11-30: Use `docker compose --profile seed run --rm -e SEED=43 -e SCALE=small seed` to generate and load a fresh five-incident dataset. Verified the Compose configuration; the seed job was not run against the existing database.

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
- 2026-11-29: The run limits are hard ceilings, not targets. A call that fails after reaching the model (a failed repair, retries used up) is still charged to the step; the gateway reports what it used on the exception. Retries and the fallback model resend the same request and count once. (R36, R96)
- 2026-11-29: The token budget is checked before each uncached request: input estimate + `LLM_OUTPUT_ALLOWANCE_TOKENS` must fit in what is left of the run's 25 k; otherwise the step takes its deterministic path. Before this, tokens were only checked between nodes, after they were spent. (R60, R96)
- 2026-11-29: The rate limiter gives up rather than wait past the point where a full request still fits before the run deadline. Deterministic steps still run after the deadline, so a run always ends with a report. (R58)
- 2026-11-29: The repair prompt goes through the same checks as the first prompt: the echoed answer is masked and quarantined, and size, token budget and daily quota are checked (it skipped all four). Found in the status audit; no leak was observed. (RULES 4, 9, 10)
- 2026-11-29: Specialists start only on their trigger. A model suggestion is noted in the reason; on its own it had started the cascade analyser in 9 recorded runs, all single two-service failures. The cascade fallback rule now checks that 3+ services fail in dependency order (within the skew tolerance), as DESIGN §2 says, instead of counting services. No report changes: the cascade report does not feed the solution.
- 2026-11-29: Competing evidence is a review trigger (TC-06): a second, low-relevance change on a failing service, or a non-benign error code outside the origin's failure chain. It only adds reviews. Built after the test run, with the test runs in view, so its replay on recorded runs (flags 4 of 6 ambiguous incidents, none of the other 34) is a consistency check rather than a held-out result.
- 2026-11-29: The eval report counts schema validity per logical request (a repair row no longer counts as a valid first try), and adds the unsupported-claim rate and a calibration table. The frozen test run had no repairs, so its numbers are unchanged.
- 2026-11-30: Fix steps are written for the person doing them: `FixStep` gains `where`, `how`, `check` and `source_ref`; known issues and runbooks write numbered Resolution steps with Where/How/Check lines (`data_gen/kb_resolutions.py`), keeping the old action wording so fix-coverage scoring is comparable; solution prompt v3; a source the model was not shown is dropped. `GET /runs/{id}` returns `references`, what each cited ID is, built from the run's own step outputs plus the log table. The UI is split into modules with the verdict in plain words, one panel per agent, and four tabs. Postmortems keep their one-line history. Dev retrieval 0.94 → 0.92 (boundary shifts among same-code postmortems); every category, origin and baseline fix score unchanged.
- 2026-11-30: Edge-case audit of the running system (docs/EDGE_CASE_AUDIT.md, `scripts/edge_case_audit.py`). Decisions from it: a run's `llm_calls` is the sum of its steps' logical calls, as the budget counts them; NUL characters are dropped from free text (PostgreSQL can't store them); a correction must name a category or origin; with no failing request, only a coded, non-benign error names an origin; the deterministic report cites the lines that blame a silent origin; a `running` run more than `RUN_DEADLINE_S + RUN_ORPHAN_GRACE_S` old is closed when read; every pool checks a connection before handing it out; the UI stops at the health check when the database is down. The 40 labelled incidents and the dev baseline give the same answers as before.
- 2026-11-30: Review fixes. (1) Reading a run closes only that run as an orphan, and never one this API process has queued or is running (a run waiting for one of the 2 workers could pass 240 s and be failed while alive); `finish_run` no longer changes a `failed` run, so a late finish cannot flip it back to `completed` with the old error. (2) A Resolution with a single numbered step stays one step (RB-K8S-01 and RB-OBS-01 came out as five, three with an empty action). (3) `references` describes only IDs the run showed the model; a made-up `log:` ID is no longer looked up and an unseen chunk is no longer described as its document. (4) Review reasons and error text in Streamlit warning and error boxes are escaped (RULES 14). (5) A correction sends only the fields the reviewer changed; an unchanged correction is refused in the form. (6) A low-relevance change counts as competing evidence only on a service that itself failed (timeline entry or non-benign code), not on one the model only pointed at. Checked on the generated data: the three ambiguous incidents flagged by a change (INC-2324, INC-2672, INC-2864) put their deploy on a failing api-gateway, so they stay flagged; the rule is narrower, so it adds no review.
- 2026-11-30: README rewritten as the full guide (what it does, input and output, run flow, high- and low-level design, stack, set-up, run, test, deploy, every environment variable). Deploy is documented as what the POC supports, Compose on one machine, with the production gaps from SECURITY.md listed rather than a deployment that does not exist. The previous README is the pre-edit copy kept outside the repo.
- 2026-12-01: docs/USER_GUIDE.md added: a step-by-step walkthrough of the UI for explaining the app to engineers, linked from the README. Labels taken from the UI code.
- 2026-12-01: Four workflow bugs from docs/IMPROVEMENT_REPORT.md fixed, each with a regression test.
  - **§2.7:** `expand_search` now goes straight to `solution`. Before, it went back through `knowledge_search`, which re-ran the original query and overwrote the expanded hits, so the expansion and its LLM call were wasted.
  - **Side effect of §2.7:** with the expanded hits kept, the deterministic expansion words lifted KI-003 (CACHE_TIMEOUT) to cosine 0.804 for the two dev unknowns, and they stopped abstaining. Decision (owner's choice): the expanded search counts as relevant only on an exact error-code match. Its hits still reach the solution.
  - **§2.8:** a verifier "revise" that the run cannot afford (no LLM call left) becomes `needs_human`. That applies the 0.4 cap and sends the run to review; before, the run finalized uncapped and unreviewed. This closes the first item of the 2026-11-30 code review.
  - **§2.10:** new review reason "no single origin" for a named category when the correlation pattern is `unclear` or `multiple_independent`. Owner's choice over lowering the 0.6 cap, so both documented numbers stay.
  - **§2.11:** latency rows from services outside the taxonomy are skipped, as cluster rows already were; before, `ServiceId()` raised and failed log analysis.
  - **Check:** dev no-LLM eval, same answers as 2026-11-29 on 14 of 15 incidents; INC-2253 Recall@5 rose from 0.67 to 1.00. Not yet run with the LLM.
- 2026-12-01: Fix coverage is scored on each step's action, where and how (`eval/scoring.py`), for both systems (owner's choice). Before, only the one-line action was read, so correct steps that named the service or the change only in `where` or `how` counted as misses. Dev: 0.69 → 0.96 for both the LLM and the baseline. Earlier reports keep the old rule; EVALUATION.md gives both numbers for the second test run.
- 2026-12-01: Working tree committed (`36b38d5`, local), then the test split ran a second time with the owner's approval. Full system: top-1 17/17, origin 25/25, abstention 4/4, fix coverage 0.88 action-only (Day 4: 0.57) and 0.93 full step, review 10/25, p50/p95 9.1/13.3 s. Baseline: 0.83 and 0.88. The gain over Day 4 comes from showing the Resolution section, not from the scorer.
- 2026-12-01: P1 fixes from the code audit (`reports/CODE_AUDIT_2026-12-01.html`, findings 1–3), approved by the owner.
  - **Network errors fall back:** `GeminiClient.generate` turns `httpx.TransportError` (no network, DNS failure, reset) and any other SDK `APIError` into `LLMServerError`. Before, a lost connection escaped as a raw `httpx.ConnectError` and failed the run instead of giving the deterministic report.
  - **Custom incidents:** the title and symptom are checked again after masking, because placeholders can be longer than the text they replace. Too long → 422 with a plain message (new `InvalidInput`). A duplicate ID inserted by a parallel request → 409. Both were a 500 before.
  - **Review comments are masked** (RULES 9) at the top of `RCAService.review`, so neither `app.human_reviews` nor the checkpoint holds the raw text; too long once masked → 422. Comments stored before this change stay as they were.
  - **Check:** new `tests/unit/test_gemini_client.py` and `tests/unit/test_rca_service.py`; 640 unit tests and Ruff clean; Docker integration suite 685 passed, 4 skipped (git-only secret scans).
- 2026-12-01: Code audit findings 4–7, approved by the owner. No schema, setting or dependency changes.
  - **One review at a time:** `RCAService.review` holds a process lock (the API is one uvicorn process) and reads the run's status inside it. An exact repeat of the latest stored review is not stored again. Before, a double click on a paused run resumed it twice and stored two reviews. A different later review of a finished run is still recorded, as before. A database-level guarantee would need a schema change and was not made.
  - **One live run per incident:** `start_run` returns the run already queued or running in this process for the incident instead of starting another, so repeated Analyze clicks no longer spend the quota again. The check and the insert share a lock.
  - **Deadline starts at the worker:** `deadline_at` is set in `_execute`, when a worker picks the run up. Before, a run that waited in the queue lost that time and could fall back to the evidence-only report.
  - **Fallback lookup cannot fail the run:** `fallback._resolution_from_doc` uses `try_call`; a failed `get_kb_doc` gives a report without fix steps and a note in the trace.
  - **Host header check:** `TrustedHostMiddleware` allows `127.0.0.1`, `localhost` and `api` (the Compose service name) and answers 400 to anything else, against DNS rebinding. The list is a constant in `api/main.py`; moving it to `config/rca.env` would add a setting. Test clients use `base_url="http://localhost"`.
  - **Check:** 651 unit tests and Ruff clean; Docker integration suite 696 passed, 4 skipped (git-only secret scans).
- 2026-12-01: Code audit findings 8–12, approved by the owner. No database schema, setting or dependency changes.
  - **Masking (8):** new patterns for AWS keys, GitHub tokens, `sk-proj-` keys, URL credentials, values after `password=`/`token=`/`api_key=` (only the value is replaced; after `key:` it must hold a digit) and `::` IPv6. Evidence IDs are protected only in the exact citation format (`REF_ID`), so `log:alice@corp.com` is masked. Masking all 154,064 records of the seed-42 medium dataset gives the same output as before, so the stored data needs no re-seed.
  - **Retry-After (9):** no backoff sleeps past the deadline, and a Retry-After longer than the time left goes straight to the fallback model.
  - **Step failures (10):** `_step` logs the traceback with the run ID. A domain error keeps its message; any other exception reaches the step trace and the UI only as its type, because driver text can hold stored values.
  - **Tests (11):** regression tests for findings 1–10 and 12. Not done: a CI job (needs a repository host and approval for new files under `.github/`) and unit tests for `eval/judge.py`, `eval/run_eval.py`, `rag/ingest.py` and `data_gen/seed.py`.
  - **Truncation (12):** benign clusters are ranked after the rest in SQL, so they are dropped first, and benign spans are filtered in SQL before the cap. `ErrorSummary`, `FailingSpans`, `LogFindings` and `CorrelationReport` gained `truncated` (default false, so stored runs and checkpoints still load). When a cap drops relevant rows, the run goes to review with "busy window: not every log line was read". Deploy events keep the latest 50.
  - **Check:** 670 unit tests and Ruff clean; Docker integration suite 718 passed, 4 skipped (git-only secret scans), including the new log-tool cap tests against the seeded database.
  - **Live check (same day, API and UI rebuilt):**
    - A foreign `Host` gets 400, and the UI reaches the API as `api`.
    - INC-2253 (dev, known): two Analyze clicks gave one run. It completed unreviewed with DB_POOL_EXHAUSTION on payment-service at 0.99, 4 model calls, 6 cited references all described, and 3 fix steps sourced from `kb:KI-007#c3`.
    - INC-2736 (dev, unknown): paused for review ("confidence 0.50 < 0.6; root cause unknown").
    - Reviewing INC-2736: two simultaneous approvals with an email in the comment stored one review, with the address as `<EMAIL_…>`. The raw address is in no checkpoint table.
    - About 8 model requests used.
- 2026-12-01: Code audit findings 13–18, approved by the owner (committed with 1–12 as `5da78d7` first). No database schema or dependency changes; three new settings.
  - **Dead code removed (13):** `Evidence`, `is_ref_id` and `REF_ID_PATTERN` (`schemas/evidence.py` keeps only `REF_ID`), `KnowledgeResult.evidence()` and `RawResponse.finish_reason`. None had a caller in `src/`, `tests/` or `scripts/`. The checkpoint allow-list no longer lists the emptied module.
  - **Settings (14):** `RUN_WORKERS` (2), `DB_POOL_SIZE` (5) and `CHECKPOINT_POOL_SIZE` (4) in `config/rca.env`, with today's values, so nothing changes until they are edited. The confidence caps and other agent constants stay in code: they are tuned rules rather than deployment settings.
  - **Checkpoints (15):** the seed now empties `orchestration.checkpoints`, `checkpoint_blobs` and `checkpoint_writes` along with the runs (676 of 867 checkpoint threads in the database belonged to deleted runs). `checkpoint_migrations` stays. Checked in a rolled-back transaction; the database was not re-seeded. `app.llm_cache` got no expiry: the seed already truncates it, the key covers every input, and growth is bounded by the daily quota (161 rows now). Purging it from the API would need a DELETE grant on an existing volume.
  - **Token estimate (16):** the response schema and tool declarations count toward the per-prompt cap and the run budget. The largest recorded prompt is 2,665 tokens against the 8,000 cap, so nothing current is refused.
  - **Cache key (17):** a fallback model's answer is no longer cached under the requested model's key.
  - **Reviewer name (18):** the schema comment and DATA_DICTIONARY.md now say `rca-eval`, the name `run_eval.py` uses.
  - **Check:** 672 unit tests and Ruff clean; Docker integration suite 720 passed, 4 skipped (git-only secret scans). The running API container still has the `5da78d7` code until it is rebuilt.

- 2026-11-29: Log and error messages in the synthetic data are written in plain English (`Could not get a database connection within 5000 ms: the connection pool is full …` instead of `Timeout acquiring DB connection after 5000ms (pool active=10/10 …)`), and the error-code meanings in `taxonomy.py` match. Codes, timings and labels are unchanged. Caller messages keep the "call to X" / "upstream X" phrase because error correlation follows it; a unit test holds that. The example lines in the source spec (docs/source/06) keep the old style; the repo's DATA_DICTIONARY.md is the reference now. The frozen test run predates this change.
- 2026-11-29: The sequential runner closes its runs like the graph does: `completed`, or `failed` with the reason (and the failing step marked `error`). Its rows used to stay `running` until the API's startup sweep failed them, which counted test and retrieval-check runs as failures in analytics (NFR-5: every run ends completed, awaiting_review or failed).
- 2026-11-29: Code audit. Removed what nothing used: settings `CORRELATION_NARRATIVE` (the narrative call was never built), `QUERY_LOGS_MAX_ROWS` (the cap lives in the tool's argument model), `TRACE_RETENTION_DAYS` (no purge job exists; retention stays in the production backlog) and `API_BASE_URL` (the UI reads it from its own environment); `CascadeReport.first_failing_dependency` (always equal to the origin); `Repository.set_status`, `DailyQuota.remaining` and `chunking.section_text` (used only by tests).
- 2026-11-29: Tool failures raise domain exceptions (RULES 22): `ToolNotAllowed` is a `ToolError`, and invalid arguments or a database error raise `ToolError`, not a bare `RuntimeError`.
- 2026-11-29: `BASELINE_LOOKBACK_MIN` is read from config; the log tools had their own hard-coded 120 minutes (RULES 18). Same value, so no result changes.
- 2026-11-29: JSON log lines with the run ID (RULES 23), configured at API startup with `LOG_LEVEL`; until now nothing set logging up.
- 2026-11-29: `/health` pings the database instead of counting today's model requests.
- 2026-11-29: Every module, class and function in `src/` and `scripts/`, and every test helper, has a docstring. The exceptions are the Pydantic models sent to Gemini as schemas (`schemas/llm.py`, `JudgeLLM`) and the `ServiceId` enum: Pydantic copies a docstring into the JSON schema, which would change the prompt and every cache key, so they carry a comment instead.
- 2026-11-28: The test image is a `test` stage of the app image (dev tools added); tests, scripts and config are mounted read-only, and it gets DB passwords but no Gemini key.

## Known issues / risks

- Success criterion half met. The second test run (2026-12-01) puts the full system ahead of the no-LLM baseline on fix coverage (0.88 vs 0.83 action-only, 0.93 vs 0.88 full step), but top-1 still ties at 17/17. Top-1 needs harder (real) incidents to separate them. It was the test split's second use, so it confirms the fix rather than giving a fresh held-out result.
- RPM/RPD and the billing state (D1.1) are the owner's to confirm on AI Studio.
- Docker Desktop must be running for the DB steps and integration tests (they skip otherwise).
- Reseeding wipes runs and reviews, and since 2026-12-01 their LangGraph checkpoints; fine for the POC, noted for the demo.
- Ambiguous incidents come back at 0.95 confidence. The competing-evidence trigger now sends 4 of the 6 to review (confirmed live on the 2 dev ones); INC-2470 and INC-2825 show no second signal and still finish unreviewed.
- Mean LLM calls per run is 4.1 on dev (target ≤ 4) and retrieval p95 was 354 ms in the last dev run (target ≤ 300 ms, 215 ms on the test run). Both within the hard limits; watch them in the pilot.
- Back-to-back runs spend about half their time waiting on the rate limiter (12 requests a minute); an eval batch of 25 incidents takes roughly 8–10 minutes.
- On clean synthetic data the no-LLM baseline already gets 15/15 dev categories and tied on test; EVALUATION.md and the manager summary say so. (R98)
- The frozen test run and the live dev runs used the old log wording; the model has not run on the plain-English messages yet. Dev retrieval and the no-LLM baseline are unchanged.
- `reports/` is git-ignored, and the runs behind the reported numbers are gone from the database (re-seeding clears runs). The report files are the only record.
- Test incidents clutter the incident picker: the audit, the integration tests and the custom-incident form all write into the shared database, and nothing can delete a custom incident short of a re-seed.
- Reviews and the one-run-per-incident rule are guarded by process locks, which hold only while the API runs as one process (the Dockerfile starts one uvicorn worker). More workers would need a database-level guard.
- The integration tests assume the database holds the medium seed-42 dataset in `data/`, and `test_retriever_db` re-ingests `data/kb` into the shared database. On 2026-11-30 the database held a small dataset, so 4 failed; re-seeded the same day (40 incidents, 153,854 lines, 52 documents, all runs cleared) and they pass.
- Review comments stored before 2026-12-01 are unmasked; new ones are masked (decisions log). A re-seed clears the old ones.
- Re-seeding empties `app.llm_calls` (TRUNCATE ... CASCADE), so the local daily quota counter restarts at 0 even though Google already counted that day's earlier requests.

## Prompt changes

| Date | Prompt | Version | Change |
|---|---|---|---|
| 2026-11-29 | judge | v1 | new: correctness and groundedness rubric for the LLM-judged sample |
| 2026-11-30 | solution | v3 | each fix step gets where, how, check and the kb: reference it came from, copied from a document's Resolution when shown; checked live on 5 dev incidents: all 15 steps filled and sourced, 21/21 schema-valid |
| 2026-11-29 | solution | v2 | build the fix from a document's "Resolution:" text when it is shown, keeping each step that applies (after the test run; checked on dev) |

## Next steps

- Owner: confirm RPM/RPD and that no billing account is linked (D1.1).
- Owner: rehearse the demo twice, record the backup capture, decide on the pilot (docs/manager_summary.md).
- Owner: decide whether the reports EVALUATION.md cites go into the repository (`reports/` is git-ignored). The working tree was committed as `36b38d5` on 2026-12-01 (local, not pushed).
- Done 2026-12-01: second test run (`test-20261201T110612Z-llm`, `test-20261201T111420Z-nollm`), reported in EVALUATION.md next to the first.
- Open fix-coverage misses on test: *extend broker volume* (both DISK_FULL incidents) and *restore DB_POOL_MAX* (INC-2235, worded "set DB_POOL_MAX back to 50").
- No quota needed: time a cold start; decide whether custom incidents need a delete or hide action.
- Pilot: an ambiguity signal for concurrent faults that leave no second change and no error code outside the failure chain (INC-2470, INC-2825 still finish unreviewed). Candidates: a second relevant KB document with a different category and a close score, or a latency shift on a service outside the chain. Tune it on real incidents, not on this test split, which has now been looked at.
- Code audit (2026-12-01, `reports/CODE_AUDIT_2026-12-01.html`): all 18 findings fixed, except a CI job (11) and expiry for `app.llm_cache` (15, see the decisions log). Findings 8, 13 and 15 need approval (re-seed, deleting code, stored data).
- Improvement review (2026-12-01): [docs/IMPROVEMENT_REPORT.md](docs/IMPROVEMENT_REPORT.md) lists the open weaknesses with file references and a suggested order. The four confirmed workflow bugs (§2.7, §2.8, §2.10, §2.11) are fixed (decisions log, 2026-12-01). Next in the suggested order: the rest of step 1 (hide raw errors, check the masking secret at startup); masking review comments and the 409 on a duplicate incident are done (code audit, above). Items marked "needs approval" change schema, grants or stored data.
- Done 2026-12-01: dev run with the LLM after the four fixes (`reports/eval_dev-20261201T104546Z-llm.md`), compared with `eval_dev-20261129T121711Z-llm.md`.
  - **Answers:** all 15 incidents give the same category and origin; the unknowns still abstain (2/2); Recall@5 is 0.92 (was 0.91); fix coverage is 0.69 (unchanged).
  - **Review:** the same 6 of 15 runs go to review.
  - **What the fixes did on dev:** the two unknowns ran the expanded search with the model's rewrite and stayed UNKNOWN, so the code-match-only rule holds with the model too. INC-2672 regenerated once, with a call left, the normal path. No dev incident has an `unclear` or `multiple_independent` pattern, and none ran out of calls before a revision, so the new review reason and the `needs_human` downgrade are covered by unit tests only.
  - **Caveats:** 11 of the 15 incidents replayed cached answers from the first attempt of this run, on the same code; 14 new requests were sent. The latency figures are therefore not comparable.
  - **Interruption:** the first attempt stopped at incident 12 when all containers were removed and recreated at 10:43 UTC from outside this session. The data volume was kept. Its INC-2143 run was left `running`; reading it or the next API start marks it failed.
