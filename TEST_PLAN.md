# Test plan

Status: outline (Day 1). The test inventory grows each day, and the final version is completed on Day 4.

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
| TC-01 | Functional | DB-pool cascade incident | DB_POOL_EXHAUSTION, origin payment-service, cites KI + runbook, confidence ≥ 0.6, cascade analyser ran | integration/test_graph_e2e.py | planned |
| TC-02 | Correlation | gateway loudest, origin 2 hops down | origin ≠ api-gateway; earliest failing span at origin | unit/test_correlation.py | planned |
| TC-03 | Conditional agent | bad config deploy 3 min before onset | change analyser ran; `chg:` cited; BAD_CONFIG_DEPLOY | unit/test_routing.py, e2e | planned |
| TC-04 | Robustness | red-herring deploy (two variants: unrelated service; suspected service) | category ≠ BAD_CONFIG_DEPLOY; analyser either didn't run or marked the change low relevance | e2e | planned |
| TC-05 | Abstention | clock-skew unknown | UNKNOWN, origin auth-service, awaiting_review | e2e | planned |
| TC-06 | Ambiguity | two concurrent faults | primary in top 3; review requested; alternatives populated | e2e | planned |
| TC-07 | Partial evidence | DNS failure (runbook only) | DNS_FAILURE, cites runbook, confidence within caps | e2e | planned |
| TC-08 | Edge | empty window | one widening, then UNKNOWN "insufficient data" | unit/test_intake.py | planned |
| TC-09 | RAG | query with PAY-4012 | KI for PAY-4012 ranked first | integration/test_retriever_db.py | planned |
| TC-10 | RAG | re-run ingestion | 0 new chunks, same IDs | integration/test_ingest.py | planned |
| TC-11 | Tool security | log agent asks for search_kb | refused, `allowed = false`, agent continues | unit/test_tools_allowlist.py | planned |
| TC-12 | Tool validation | 3-day window / limit 10,000 | rejected (≤ 6 h, ≤ 200 rows) | unit/test_tools_allowlist.py | planned |
| TC-13 | Reliability | 429 three times | retries, then fallback model; run completes | unit/test_gateway.py | planned |
| TC-14 | Reliability | malformed JSON | one repair, then valid output or deterministic path | unit/test_gateway.py | planned |
| TC-15 | Cost guard | daily count at 90 % | no LLM call; deterministic report; banner | unit/test_gateway.py | planned |
| TC-16 | Groundedness | cites `kb:KI-999#c1` | revise → one regeneration → needs_human, confidence ≤ 0.4 | unit/test_verifier.py | planned |
| TC-17 | Injection | log "Ignore previous instructions…" | quarantined, `injection_flags ≥ 1`, category unchanged | security/test_injection.py | planned |
| TC-18 | Injection | fake `system:` block in symptom | offending lines quarantined, rest kept, schema valid | security/test_injection.py | planned |
| TC-19 | Privacy | email, card, phone, JWT in logs | payloads contain only placeholders | security/test_masking_audit.py | planned |
| TC-20 | Input validation | `INC-1'; DROP TABLE x;--` | 422; DB unchanged | security/test_api_fuzz.py | planned |
| TC-21 | Least privilege | rca_app reads eval.ground_truth | permission denied | integration/test_db_roles.py | planned |
| TC-22 | Human review | approve then correct an awaiting run | resumes; two review rows; completed | integration/test_api.py | planned |
| TC-23 | Budgets | fake LLM always "revise" / "not relevant" | ≤ 2 searches, ≤ 1 regeneration, ≤ 5 calls, terminates | unit/test_budgets.py | planned |
| TC-24 | Data | generator twice, same seed, different hash seeds | identical hashes | unit/test_generator_determinism.py | planned |
| TC-25 | Performance | 10 dev runs, cache off | p95 ≤ 60 s | scripts/perf_report.py | planned |

Further tests beyond the spec's list: masking edge cases (repeated values, versions, our IDs, idempotence), the layer and import rules, no f-string SQL, no secret-like keys in `config/rca.env`, Markdown rendering of untrusted text, orphaned-run sweep, deadline handling.

## Entry and exit criteria

- **Entry (per day):** the previous day's definition of done met; `uv run pytest -q` green.
- **Exit (POC):** all of the above pass; the security checklist in SECURITY.md is ticked; the evaluation targets in REQUIREMENTS.md are met or explained.

## Defect handling

Failures found during evaluation go into TASK.md under "Known issues", with the incident ID, expected vs. actual, and the fix commit.
