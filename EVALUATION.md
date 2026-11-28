# Evaluation

Status: retrieval and the no-LLM baseline measured on dev (Day 2). Full-system results on the test split come on Day 4.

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

### Day 2: retrieval and deterministic baseline, dev split (no LLM)

`uv run python -m rca.eval.retrieval_check --split dev`. Seed 42, medium scale, 15 dev incidents, no LLM calls.

| Date | Change | Recall@5 | MRR | Origin | Baseline category | Top cosine: known min / unknown max |
|---|---|---|---|---|---|---|
| 2026-11-28 | τ = 0.70 (initial) | 0.96 | 0.96 | 15/15 | 13/15 | 0.726 / 0.742 |
| 2026-11-28 | τ = 0.80 | 0.96 | 0.96 | 15/15 | 15/15 | 0.726 / 0.742 |
| 2026-11-28 | + known-issue tie-break bonus 0.005 | 0.94 | 1.00 | 15/15 | 15/15 | 0.726 / 0.742 |

What this says:
- **Origin detection is solid on dev (15/15)**, including the cases built to fool it: a cache with no error of its own (latency rule), OOM-killed pods (blame-following), an external provider with no logs (catalogue `points_to`), and a hung worker pool (latency rule).
- **τ** had to move from 0.70 to 0.80. At 0.70 the two dev "unknown" (deadlock) incidents passed the relevance gate on cosine alone (0.742) and the baseline answered DB_POOL_EXHAUSTION. Every known case passes on an exact code match, so cosine is only trusted above the unknowns.
- **The known-issue bonus** puts the curated answer first (MRR 1.00) at the cost of one relevant postmortem falling out of the top 5 in one incident.
- **Caveat:** the no-LLM baseline already scores 15/15 on dev categories. On clean synthetic data the knowledge base plus exact codes do most of the work, so the LLM's measurable contribution is expected mainly on the test split's ambiguous, noisy and unknown cases and in report quality (reasoning, alternatives, fix wording). The Day 4 report states this either way.
- These are dev numbers and were used for tuning. They are not the reported results.

### Day 3: live smoke, 5 dev incidents (not a reported result)

Run through the Docker API with `gemini-3.5-flash-lite`, one incident per difficulty, back to back, cache cold for these prompts.

| Incident | Difficulty | Truth | Answer | Origin | Confidence | Outcome | Latency (of which rate-limit wait) | LLM calls |
|---|---|---|---|---|---|---|---|---|
| INC-2253 | known | DB_POOL_EXHAUSTION | DB_POOL_EXHAUSTION | payment-service | 0.95 | completed | 6.0 s (0.1 s) | 4 |
| INC-2068 | noisy | MQ_CONSUMER_LAG | MQ_CONSUMER_LAG | notification-service | 0.95 | completed | 19.9 s (11.3 s) | 4 |
| INC-2058 | cascading | THIRD_PARTY_TIMEOUT | THIRD_PARTY_TIMEOUT | ext-payment-provider | 0.95 | completed | 19.1 s (12.3 s) | 4 |
| INC-2324 | ambiguous | AUTH_KEY_MISMATCH | AUTH_KEY_MISMATCH | auth-service | 0.95 | completed | 20.2 s (11.6 s) | 4 |
| INC-2736 | unknown | UNKNOWN | UNKNOWN | inventory-service | 0.50 | awaiting_review (confidence, unknown) | 25.0 s (12.3 s) | 5 |

- 5/5 categories right, no fallback model, no deterministic report, no step errors. The unknown case used the query expansion and stayed within 5 calls.
- About 12 s of each later run is the token bucket pacing back-to-back runs at 12 requests a minute (80 % of 15 RPM). Model time was 6–12 s per run.
- The ambiguous case came back at 0.95. Ambiguous cases should usually carry alternatives and lower confidence; watch calibration on the test split.
- Dev incidents, used during development: a smoke check, not an evaluation result.

### Full system, test split

*Pending (Day 4).* Each run adds a row: date · commit · model · top-1 · top-3 · origin · abstention · R@5 · MRR · citation validity · p50/p95 · tokens.

## Error analysis

*Pending (Day 4).* Every wrong top-1 case on dev is examined, grouped by difficulty.
