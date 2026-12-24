# Analytics

Operational numbers for the assistant: how fast it is, what it costs in quota, how often it falls back, and how often people agree with it. Accuracy lives in [EVALUATION.md](EVALUATION.md); this file is about behaviour in use.

Status: metrics checked 2026-12-24. The figures below are from two shop-data runs of November 2026; newer latency, calls and review rates, on the IT data, are in [EVALUATION.md](EVALUATION.md#results). No demo traffic has been measured yet.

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
| LLM calls per run | logical calls, including cache hits and calls that failed after reaching the model; the sum of the steps' calls, as the run budget counts them (until 2026-11-30 failed calls were left out) | mean ≤ 4, max ≤ 5 |
| API requests per day | non-cached `llm_calls` rows by Pacific date | warning at 40 % of RPD, stop at 90 % |
| Tokens per run | input + output + thinking | ≤ 18 k (25 k until 2026-12-19) |
| Cache hit rate | cached ÷ all `llm_calls` | high during development and repeated evals |
| Fallback-model rate | runs with ≥ 1 call on the fallback model or the backup provider | watch for quota trouble |
| Deterministic-report rate | runs whose report came from the deterministic path | should be near 0 with a healthy key |
| Schema repair rate | calls that needed a repair ÷ all calls | ≤ 10 % |
| Tool refusals | `tool_calls.allowed = false` | expected 0 outside tests |
| Injection flags | quarantined lines per run | matches the 5 seeded injections in the dataset |
| Review rate | runs that ended awaiting_review | n/a |
| Approval / correction / rejection | share of `human_reviews.decision` | how often people agree |
| Estimated time to diagnose | assistant p50 latency vs. the manual first-hour baseline from the spec | for the manager summary; an estimate, stated as such |

Reports: `uv run python -m rca.eval.perf --eval-run <eval run id>` writes `reports/perf_<eval run id>.md`; `rca-eval` writes the accuracy report next to it. The SQL lives in `src/rca/eval/perf.py` and `src/rca/eval/report.py`, so the numbers can be regenerated for any run still in the database.

## Figures (evaluation runs)

| Metric | Test, frozen (`test-20261128T182957Z-llm`, 25 runs) | Dev, cache off, after the fixes (`dev-20261129T121711Z-llm`, 15 runs) | Target |
|---|---|---|---|
| Latency p50 / p95, excl. rate-limit wait | 6.7 s / 36.5 s | 8.4 s / 10.2 s | ≤ 25 s / ≤ 60 s |
| Rate-limit wait, mean per run | 10.4 s | 11.4 s | reported separately |
| Time in Gemini, p50 per run | 6.2 s | 7.8 s | n/a |
| LLM calls per run, mean / max | 3.9 / 5 | 4.1 / 5 | ≤ 4 / ≤ 5 |
| Tokens per run, in / out / thinking (mean) | 5 243 / 874 / 381 | 5 515 / 839 / 804 | ≤ 25 k in total |
| Cache hits | 0 | 0 (cache off) | n/a |
| Fallback-model runs | 0 / 25 | 0 / 15 | watch |
| Deterministic reports | 0 / 25 | 0 / 15 | near 0 |
| Schema valid first try | 98/98 logical requests, no repairs | 61/61, no repairs | ≥ 90 % |
| Retrieval (`search_kb`) p50 / p95 | 149 ms / 215 ms | 250 ms / 354 ms | ≤ 300 ms p95 |
| Runs sent to review | 8 / 25 | 6 / 15 | n/a |

Slowest steps on the test run (mean, including rate-limit waits inside the step): log analysis 9.7 s,
solution 8.1 s, verifier 3.1 s. Knowledge search, correlation and the specialists each take well
under a second.

Not measured yet: approval, correction and rejection rates (the demo database holds no
reviews yet; tests write theirs to `rca_test`) and the time-to-diagnose comparison, which
needs a demo run timed against the spec's manual baseline. The runs behind these figures were
cleared from the database by later re-seeds; the numbers survive in the `reports/` files named
above.

