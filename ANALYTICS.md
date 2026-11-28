# Analytics

Operational numbers for the assistant: how fast it is, what it costs in quota, how often it falls back, and how often people agree with it. Accuracy lives in [EVALUATION.md](EVALUATION.md); this file is about behaviour in use.

Status: metric definitions (Day 1). Figures are filled in from `reports/perf_*.md` and the database on Day 3–4.

## Sources

| Table | Grain | Used for |
|---|---|---|
| `app.analysis_runs` | one row per run | latency, status, run mode, totals |
| `app.agent_steps` | one row per node execution | where time goes; fallbacks per agent |
| `app.llm_calls` | one row per LLM request (cache hits flagged) | quota, tokens, cache hit rate, retries, fallback model, schema validity |
| `app.tool_calls` | one row per tool call | tool usage, refusals |
| `app.human_reviews` | one row per review | approval and correction rates |

Demo, eval and test runs are separated by `analysis_runs.run_mode`. Unless stated otherwise, the figures below are for `demo` runs.

## Metrics

| Metric | Definition | Target / note |
|---|---|---|
| Latency p50 / p95 | `latency_ms` (analysis time, set when the run completes or pauses for review), minus `rate_limit_wait_ms` | ≤ 25 s / ≤ 60 s |
| Rate-limit wait | `rate_limit_wait_ms` per run | reported separately; it's the main source of latency in eval batches |
| Time per agent | mean `duration_ms` by `agent_name` | find the slowest node |
| LLM calls per run | logical calls, including cache hits | mean ≤ 4, max ≤ 5 |
| API requests per day | non-cached `llm_calls` rows by Pacific date | stop at 90 % of RPD |
| Tokens per run | input + output + thinking | ≤ 25 k |
| Cache hit rate | cached ÷ all `llm_calls` | high during development and repeated evals |
| Fallback-model rate | runs with ≥ 1 call on the fallback model | watch for quota trouble |
| Deterministic-report rate | runs whose report came from the deterministic path | should be near 0 with a healthy key |
| Schema repair rate | calls that needed a repair ÷ all calls | ≤ 10 % |
| Tool refusals | `tool_calls.allowed = false` | expected 0 outside tests |
| Injection flags | quarantined lines per run | matches the 5 seeded injections in the dataset |
| Review rate | runs that ended awaiting_review | — |
| Approval / correction / rejection | share of `human_reviews.decision` | how often people agree |
| Estimated time to diagnose | assistant p50 latency vs. the manual first-hour baseline from the spec | for the manager summary; an estimate, stated as such |

Reports: `scripts/perf_report.py` writes `reports/perf_<date>.md`. The SQL for each metric will live in `src/rca/eval/report.py` so the numbers can be regenerated.
