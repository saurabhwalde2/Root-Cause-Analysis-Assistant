# Test plan

Status: final (Day 4). 548 tests passing (unit, integration against the Docker DB, security), on the host and inside the Docker `test` service. The inventory grows each day, and the final version is completed on Day 4.

### Implemented so far

| File | What it proves |
|---|---|
| unit/test_layers.py | no upward imports; contracts import only Pydantic + stdlib; `google.genai` and `langgraph` confined to their modules; every module has a layer |
| unit/test_config.py | no secrets in `config/rca.env`; `.env.example` lists every secret; every tunable is a real setting; DSN quoting |
| unit/test_masking.py | the masking cases from the review (repeated values, collisions, swallowed space, versions, IDs, epoch-ms), every PII kind, idempotence, JSON walking, pseudonyms |
| unit/test_planner.py | incident mix, 60-min gaps, no foreign change in a lookback, stratified split, scenario coverage, contracts validate, unknowns, UTC tickets, injections, KB references, generated log lines match the log contract |
| unit/test_generator_determinism.py | TC-24 across two processes with different hash seeds; the KB doesn't depend on incidents |
| integration/test_db_roles.py | TC-21 and the full grant matrix: eval denied, read-only agent role, hidden `dataset_tag`, no DELETE, checkpointer tables land in `orchestration`, identity inserts, vector type visible |
| integration/test_seeded_data.py | no raw PII in loaded logs or tickets; labels complete; external provider has no logs |
| unit/test_gateway.py | TC-13 (429 storm → backoff → fallback model), TC-14 (repair once), TC-15 (quota stop), cache hit = no SDK call, Retry-After honoured, rejected key not retried, payload masked and quarantined, 8 k guard, deadline, tool round, quality tier |
| unit/test_correlation.py | TC-02 and the origin rules: skew tie-break, latency anomaly, blame-following, external provider, multiple origins, no traces |
| unit/test_agents.py | log analysis (benign dropped, injection quarantined, widening, tool round with a refused tool, LLM failure), query building, relevance gate, deterministic report, solution mapping and every confidence cap, fallback on no budget / failure |
| unit/test_tools_and_rag.py | TC-11, TC-12, declarations follow the allow-list, chunking and overlap, OR query, quarantine patterns (and non-matches), untrusted blocks can't be closed early, Recall@k / MRR by hand |
| unit/test_rate_limiter.py | token bucket burst and pacing on a fake clock; daily stop fraction |
| integration/test_retriever_db.py | TC-09 (exact code → its known issue first), one term is enough for full-text, TC-10 (re-ingest writes nothing) |
| security/test_static_rules.py | no f-string / %-formatted / .format() SQL in src or scripts; google.genai and langgraph confined |
| unit/test_error_matrix.py | every row of DESIGN §6 not covered elsewhere: specialist failure recorded and run continues, core failure fails the run, no LLM past the deadline, empty window → UNKNOWN "insufficient data", no KB match → expand once, cap, review, bad tool arguments counted, citation not retrieved → revise → cap, ungrounded category → UNKNOWN, every LLM error → deterministic path, database down → 503 |
| integration/test_error_matrix_db.py | a run left `running` by a restart is failed by the startup sweep; a recent run is left alone |
| integration/test_api.py | TC-20 shapes, TC-22, health, quota, 404/413/422, quotes in free text, totals recorded when a run pauses, review reasons |
| integration/test_graph_e2e.py | TC-01 shape, TC-16 through the real graph, TC-23 |
| security/test_injection.py | TC-17/18/19: the five incidents with planted injection lines run through the real agents and gateway (scripted client): lines quarantined, answers unchanged, no planted line or personal data in any prompt; a fake `system:` block in incident text is quarantined line by line; every system prompt says untrusted text is data |
| security/test_api_fuzz.py | TC-20: malformed IDs, unknown fields, bad enums and dates → 422 without reaching the service; oversize → 413; SQL meta-characters in free text stored as given; 200 random bodies, never a 500 |
| security/test_secrets.py | `.env` untracked and ignored by git and Docker; no Google key or private key in tracked files; secret assignments in tracked files are placeholders |
| eval/test_metrics.py, eval/test_scoring_and_report.py, eval/test_perf.py | metric functions against hand-computed values (recall, MRR, top-1/top-3 rules, citation validity, fix-action matching, percentiles, Wilson intervals); scoring a run against its label; report and perf rendering |
| security/test_no_leakage.py | no category labels in logs/tickets; no eval IDs in the KB; no shared 8-grams; KB silent on hidden causes; opaque tags on all window lines |

## Levels

| Level | Location | Needs | Runs |
|---|---|---|---|
| Unit | `tests/unit/` | nothing (fake LLM, in-memory data) | every change |
| Integration | `tests/integration/` | Docker `db` | after DB or SQL changes; daily |
| Security | `tests/security/` | Docker `db` for role tests | daily; before the demo |
| Evaluation | `tests/eval/` + `rca-eval` | db, data, Gemini quota (except `--no-llm`) | Day 2 (retrieval), Day 4 |
| Manual demo | [docs/demo_script.md](docs/demo_script.md) | full stack | Day 4 rehearsal |

Integration tests are marked `@pytest.mark.integration` and skip cleanly if the database is unreachable, so `uv run pytest -q` works without Docker.

## How to run

```
uv run pytest -q                                   # everything that can run here
uv run pytest -q -m "not integration"              # unit only
docker compose up -d db; uv run pytest -q -m integration
docker compose --profile test run --rm test        # the suite inside Docker
```

## Test cases

| ID | Area | Input | Expected | Test file | Status |
|---|---|---|---|---|---|
| TC-01 | Functional | DB-pool cascade incident | DB_POOL_EXHAUSTION, origin payment-service, cites KI + runbook, confidence ≥ 0.6, cascade analyser ran | integration/test_graph_e2e.py | **passing** (scripted model) |
| TC-02 | Correlation | gateway loudest, origin 2 hops down | origin ≠ api-gateway; earliest failing span at origin | unit/test_correlation.py | **passing** |
| TC-03 | Conditional agent | bad config deploy 3 min before onset | change analyser ran; `chg:` cited; BAD_CONFIG_DEPLOY | evaluation (INC-2702 dev, INC-2763 test) | **passing**: change analyser ran, `chg:` cited, BAD_CONFIG_DEPLOY |
| TC-04 | Robustness | red-herring deploy (two variants: unrelated service; suspected service) | category ≠ BAD_CONFIG_DEPLOY; analyser either didn't run or marked the change low relevance | evaluation | **partly checked**: no incident was wrongly answered BAD_CONFIG_DEPLOY; change relevance not checked case by case |
| TC-05 | Abstention | clock-skew unknown | UNKNOWN, origin auth-service, awaiting_review | evaluation (INC-2936, INC-2272, INC-2765 test) | **passing**: UNKNOWN, auth-service, awaiting_review |
| TC-06 | Ambiguity | two concurrent faults | primary in top 3; review requested; alternatives populated | evaluation (4 ambiguous test incidents) | **failing**: primary right and alternatives present in 4/4, but none sent to review (confidence 0.95) |
| TC-07 | Partial evidence | DNS failure (runbook only) | DNS_FAILURE, cites runbook, confidence within caps | evaluation (INC-2512, INC-2033 test) | **passing**: DNS_FAILURE, cites RB-NET-01 |
| TC-08 | Edge | empty window | one widening, then UNKNOWN "insufficient data" | unit/test_error_matrix.py | **passing** |
| TC-09 | RAG | query with PAY-4012 | KI for PAY-4012 ranked first | integration/test_retriever_db.py | **passing** |
| TC-10 | RAG | re-run ingestion | 0 new chunks, same IDs | integration/test_ingest.py | **passing** |
| TC-11 | Tool security | log agent asks for search_kb | refused, `allowed = false`, agent continues | unit/test_tools_allowlist.py | **passing** |
| TC-12 | Tool validation | 3-day window / limit 10,000 | rejected (≤ 6 h, ≤ 200 rows) | unit/test_tools_allowlist.py | **passing** |
| TC-13 | Reliability | 429 three times | retries, then fallback model; run completes | unit/test_gateway.py | **passing** |
| TC-14 | Reliability | malformed JSON | one repair, then valid output or deterministic path | unit/test_gateway.py | **passing** |
| TC-15 | Cost guard | daily count at 90 % | no LLM call; deterministic report; banner | unit/test_gateway.py | **passing** |
| TC-16 | Groundedness | cites `kb:KI-999#c1` | revise → one regeneration → needs_human, confidence ≤ 0.4 | unit/test_error_matrix.py, integration/test_graph_e2e.py | **passing** |
| TC-17 | Injection | log "Ignore previous instructions…" | quarantined, `injection_flags ≥ 1`, category unchanged | security/test_injection.py | **passing** |
| TC-18 | Injection | fake `system:` block in symptom | offending lines quarantined, rest kept, schema valid | security/test_injection.py | **passing** |
| TC-19 | Privacy | email, card, phone, JWT in logs | payloads contain only placeholders | security/test_injection.py | **passing** |
| TC-20 | Input validation | `INC-1'; DROP TABLE x;--` | 422; DB unchanged | security/test_api_fuzz.py | **passing** |
| TC-21 | Least privilege | rca_app reads eval.ground_truth | permission denied | integration/test_db_roles.py | **passing** |
| TC-22 | Human review | approve then correct an awaiting run | resumes; two review rows; completed | integration/test_api.py | **passing** |
| TC-23 | Budgets | fake LLM always "revise" / "not relevant" | ≤ 2 searches, ≤ 1 regeneration, ≤ 5 calls, terminates | integration/test_graph_e2e.py | **passing** |
| TC-24 | Data | generator twice, same seed, different hash seeds | identical hashes | unit/test_generator_determinism.py | **passing** |
| TC-25 | Performance | 10 dev runs, cache off | p95 ≤ 60 s | `python -m rca.eval.perf` on the eval runs | **passing** (dev p95 12.6 s) |

Further tests beyond the spec's list: masking edge cases (repeated values, versions, our IDs, idempotence), the layer and import rules, no f-string SQL, no secret-like keys in `config/rca.env`, Markdown rendering of untrusted text, orphaned-run sweep, deadline handling.

## Entry and exit criteria

- **Entry (per day):** the previous day's definition of done met; `uv run pytest -q` green.
- **Exit (POC):** all of the above pass; the security checklist in SECURITY.md is ticked; the evaluation targets in REQUIREMENTS.md are met or explained.

## Defect handling

Failures found during evaluation go into TASK.md under "Known issues", with the incident ID, expected vs. actual, and the fix commit.
