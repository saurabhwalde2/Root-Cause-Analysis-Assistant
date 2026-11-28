# Evaluation

Status: final (Day 4). The test split ran once, at commit `18de195`, with the configuration frozen after dev tuning.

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

### Day 4: test split, full system (the reported result)

`uv run rca-eval --split test --judge 10`, run once at commit `18de195` (eval run `test-20261128T182957Z-llm`), `gemini-3.5-flash-lite`, τ = 0.80, solution prompt v1. The no-LLM baseline ran on the same 25 incidents (`--no-llm`).

| Metric | Over | Full system | No-LLM baseline | Target |
|---|---|---|---|---|
| Top-1 (strict) | known + noisy + cascading | **17/17** (95 % CI 82–100 %) | 17/17 | ≥ 70 % |
| Top-3 | all but unknown | **21/21** (85–100 %) | 21/21 | ≥ 85 % |
| Origin accuracy | cascading / all | **6/6** / **25/25** | 6/6 / 25/25 | ≥ 80 % |
| Abstention | unknown | **4/4** (51–100 %) | 4/4 | ≥ 60 % |
| False abstention | known + noisy + cascading | **0/17** (0–18 %) | 0/17 | ≤ 15 % |
| Review on unknowns | unknown | **4/4** | 4/4 | 100 % |
| Reports sent to review | all | 8/25 | 25/25 | — |
| Fix-action coverage, automatic (keyword) | all but unknown | 0.57 | 0.83 | ≥ 0.70 |
| Fix-action coverage, hand-checked | all but unknown | **0.74** (11 of 42 actions missing) | — | ≥ 0.70 |
| Recall@5 / MRR | cases with relevant docs | 0.89 / 1.00 | 0.89 / 1.00 | ≥ 0.80 / ≥ 0.60 |
| Citation validity (model output) | all | **1.00** | 1.00 | 1.00 |
| Evidence presence | named categories | 21/21 | 21/21 | 100 % |
| Run success | all | 25/25 | 25/25 | ≥ 95 % |
| Schema valid first try / after repair | 98 requests | 98/98 / 98/98 | — | ≥ 90 % / 100 % |
| Latency p50 / p95, excl. rate-limit wait | all | 6.7 s / 36.5 s | 0.5 s / 0.6 s | ≤ 25 s / ≤ 60 s |
| LLM calls per run, mean / max | all | 3.9 / 5 | 0 | ≤ 4 / ≤ 5 |
| Tokens per run, mean / max | all | 6 499 / 8 176 | 0 | ≤ 25 000 |

Per difficulty (full system): known 6/6, noisy 5/5, cascading 6/6, ambiguous 4/4 (top-1 on the primary label), unknown 4/4 abstained. Fix coverage (automatic) was lowest on cascading (0.42) and ambiguous (0.25).

**LLM-judged sample** (10 incidents spread across the split, one call each, rubric in `src/rca/llm/prompts/judge.md`): correctness 4.4 / 5, groundedness 4.8 / 5. Five were checked by hand, and the judge and I disagree on three of them, in both directions:

| Incident | Judge (correct. / grounded) | Hand | Why |
|---|---|---|---|
| INC-2825 | 4 / 5 | 4 / 5 | aborts the migration but never says reschedule it |
| INC-2470 | 4 / 5 | 4 / 5 | no request for a higher provider quota |
| INC-2333 | 5 / 5 | 4 / 5 | "flush the key set cache" is not *republish key set* |
| INC-2235 | 4 / 5 | 5 / 5 | "revert configuration change CHG-114" is the rollback the judge missed |
| INC-2936 | 3 / 3 | 5 / 5 | its own rubric gives 5 to UNKNOWN with the right origin and a review; the fix points at clock drift (the hidden cause) and the reasoning cites the log lines it uses |

The averages land close (judge 4.0, hand 4.4 on these five) but single scores are unreliable, so the judge is a sanity check and the metrics above are the result.

**Latency.** p95 comes from two runs: INC-2795 hit two server errors on the solution call and succeeded on the third attempt (52 s), and INC-2864 got four slow responses of about 10 s each (39 s). Rate-limit waiting, excluded above, averaged 10.4 s a run because the runs were back to back. Details: `uv run python -m rca.eval.perf --eval-run test-20261128T182957Z-llm`.

### What the numbers say

- Every target is met except automatic fix coverage, which a hand check puts at 0.74 (met).
- **On this data the model does not improve the category or the origin.** The deterministic baseline also scores 17/17 and 25/25: exact error codes, trace-based correlation and the knowledge base do that work. What the model adds is calibration and explanation: it sent 8 of 25 reports to review where the baseline (confidence capped at 0.4) sends all 25, and its reports carry reasoning and alternatives. Synthetic logs are cleaner than real ones, so this split between baseline and model will look different on real incidents.
- **Calibration is too confident on ambiguous cases:** 0.95 on all four, none reviewed (see the error analysis).
- **Where the model was worse:** fix steps. The baseline copies the matched document's Resolution section; the model never saw that section (see the error analysis) and wrote fixes from fragments and general knowledge.

## Error analysis

No incident got a wrong category or origin, on dev or test, so the analysis covers the fix steps.

**Test split, 18 actions the keyword match missed, checked by hand:**
- 7 are covered in other words: "scale or rebalance the Redis shards" for *increase cache capacity* (4), the INC-2787 re-sharding pair, "purge debug topics… reclaim disk space" for *free broker disk space*, "revert configuration change CHG-114" for *rollback deploy*.
- 11 are really missing: *reschedule migration off-peak* in all four DB_MIGRATION_LOCK incidents, *restart the service* (3), *extend broker volume* (2), *throttle* and *request a higher quota* (INC-2470).

**Cause.** In 10 of those 11, the best document's Resolution section was never shown to the model. Search ranks chunks by similarity to the query (error codes, service, symptom), so a document's Symptoms and Cause chunks win, and each document keeps at most two chunks. For example, KI-006 says "Restart inventory-service to buy time; roll back the release…", but its Resolution chunk was not among the five hits for INC-2864 or INC-2323.

**Fix (after the test run, commit `1f06a49`).** Knowledge search now attaches the best relevant document's Resolution chunk when search missed it. The solution, the verifier and the judge see it, it is citable, and solution prompt v2 asks for the fix to be built from it. Search hits, Recall@5 and the grounding rule are unchanged.

**Checked on dev only** (eval run `dev-20261128T211329Z-llm`; the test split was not run again):

| Dev split | Before (`dev-20261128T182159Z-llm`) | After |
|---|---|---|
| Top-1 / origin / abstention | 11/11 · 15/15 · 2/2 | 11/11 · 15/15 · 2/2 |
| Fix coverage, automatic | 0.81 | 0.69 |
| Fix coverage, hand-checked | 0.85 (4 actions missing) | **1.00** (none missing) |
| Citation validity / schema valid | 1.00 / 38 of 38 | 1.00 / 29 of 29 |

The automatic number went down while real coverage went up: the model now copies the knowledge base's wording ("Open a ticket with the provider", "Ask the provider for a higher limit", "Set DB_POOL_MAX back to 50"), which the keyword match does not equate with the labels' wording (*contact payment provider*, *request higher provider quota*, *restore DB_POOL_MAX*). A semantic matcher would remove this noise, but a cosine threshold was measured and rejected (non-matches scored above matches), so the hand check stays the deciding number.

**Ambiguous incidents are not flagged (TC-06 fails).** All four ambiguous test incidents got the primary category right, with an alternative listed, but at confidence 0.95 and without a review. Correlation found a single origin in each, so no confidence cap applied, and nothing else in the pipeline detects that two causes are plausible. A fix needs an ambiguity signal (for example a second relevant KB document with a different category and a close score) feeding the caps; it is in the pilot backlog, not built.

**Alternatives that restate the answer.** INC-2787 and INC-2763 listed their own category and origin again as an "alternative". The mapping now drops an alternative that repeats the answer's category and origin (commit after `1f06a49`; a unit test covers it). This changes no metric: top-3 already counts the answer itself.

**Not yet shown on test.** Confirming the fix on the test split needs a second test run (`rca-eval --split test --allow-rerun`, about 100 requests). It would be reported as a second run, next to this one, not in its place.
