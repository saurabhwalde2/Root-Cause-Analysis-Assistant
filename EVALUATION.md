# Evaluation

Status: metrics defined (Day 1). Results are added on Day 2 (retrieval, dev) and Day 4 (full system, test).

## Dataset and split

40 synthetic incidents: 10 known, 8 noisy, 10 cascading, 6 ambiguous, 6 unknown. They're split once, with a fixed seed and stratified by difficulty, into **dev (15)** for tuning and **test (25)** for the reported numbers. The split is stored in `eval.ground_truth.split`. The test split runs **once**, after the configuration is frozen, and the commit hash goes in the report.

## Metrics

| Metric | Definition | Over | Target |
|---|---|---|---|
| Top-1 | predicted category == ground truth (strict) | known + noisy + cascading | ≥ 70 % |
| Top-3 | truth ∈ {prediction} ∪ alternatives; for ambiguous cases any acceptable category counts | all except unknown | ≥ 85 % |
| Origin accuracy | predicted origin == truth | cascading (also reported overall) | ≥ 80 % |
| Abstention | share of unknown cases answered UNKNOWN | unknown | ≥ 60 % |
| False abstention | share of known cases answered UNKNOWN | known + noisy + cascading | ≤ 15 % |
| Review on unknowns | share of unknown cases that ended awaiting_review | unknown | 100 % |
| Fix-action coverage | share of `key_fix_actions` matched by a fix step (keyword first; cosine only as a hand-checked fallback) | non-unknown | ≥ 70 % mean |
| Recall@5 / MRR | relevant doc IDs among the top 5 retrieved / mean 1 ÷ rank of the first relevant | cases with relevant docs | ≥ 0.80 / ≥ 0.60 |
| Citation validity | cited IDs that exist and were retrieved in the run ÷ all cited IDs | all | 100 % |
| Evidence presence | non-UNKNOWN reports with ≥ 1 valid citation | all | 100 % |
| Unsupported-claim rate | verifier-flagged claims per report after regeneration | reports where the verifier's LLM check ran | ≤ 0.2 |
| Run success | completed or awaiting_review without an unhandled error | all | ≥ 95 % |
| Schema validity | LLM outputs valid first try / after one repair | all LLM calls | ≥ 90 % / 100 % |
| Latency | p50 / p95, cache off, excluding rate-limit waiting | perf run | ≤ 25 s / ≤ 60 s |
| LLM calls per run | logical calls, including cache hits | all | mean ≤ 4, max ≤ 5 |
| Tokens per run | input + output + thinking | all | ≤ 25 k |
| Judged solution score | LLM-as-judge rubric 1–5 on 10 cases, 5 spot-checked by hand | sample | ≥ 3.5 |
| Calibration | observed accuracy per confidence bucket | all | reported, no target |

## Reading the numbers

- With 25 test incidents, one case moves a rate by 4 points, and a group like "unknown" holds about 4 cases. Every rate is reported as a count ("19/25") with a 95 % interval.
- Synthetic data is cleaner than production logs, so these results are an upper bound.
- The **no-LLM baseline** (`rca-eval --no-llm`: correlation plus the best KB match, the same code as the fallback report) is reported next to the full system, per difficulty. The gap is the LLM's measured contribution. It should show mostly on cascading, noisy, ambiguous and unknown cases.

## Reproduce

```
uv run rca-eval --split dev --limit 3      # smoke
uv run rca-eval --split dev                # tuning (before 13:30 IST)
uv run rca-eval --split test               # once, after freezing (after 13:30 IST)
uv run rca-eval --split test --no-llm      # baseline
```

## Results

*Pending.* Each run adds a row: date · commit · model · top-1 · top-3 · origin · abstention · R@5 · MRR · citation validity · p50/p95 · tokens.

## Error analysis

*Pending (Day 4).* Every wrong top-1 case on dev is examined, grouped by difficulty.
