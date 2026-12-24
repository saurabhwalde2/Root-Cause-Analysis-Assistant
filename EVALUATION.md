# Evaluation

Status: updated 2026-12-24. The reported result is the test split run at commit `18de195`, with the configuration frozen after dev tuning. A second test run with the model followed on 2026-12-01 and confirms the fixes made after the first. Results since 2026-12-17 are mostly on the internal IT dataset; the newest come first under [Results](#results).

## Dataset and split

The demo database now holds the 15-day internal IT dataset (62 incidents, all in split `it`; incident numbers in the older IT results below belong to the 52-incident set; see [docs/IT_DATASET.md](docs/IT_DATASET.md) and the IT results below). The rest of this section and the earlier results are for the shop dataset, which can be seeded again with `DOMAIN=shop`.

40 synthetic incidents: 10 known, 8 noisy, 10 cascading, 6 ambiguous, 6 unknown. They're split once, with a fixed seed and stratified by difficulty, into **dev (15)** for tuning and **test (25)** for the reported numbers. The split is stored in `eval.ground_truth.split`. The test split is meant to run **once**, after the configuration is frozen, with the commit hash in the report; the harness refuses another run without `--allow-rerun`.

## Metrics

| Metric | Definition | Over | Target |
|---|---|---|---|
| Top-1 | predicted category == ground truth (strict) | known + noisy + cascading | ≥ 70 % |
| Top-3 | truth ∈ {prediction} ∪ alternatives; for ambiguous cases any acceptable category counts | all except unknown | ≥ 85 % |
| Origin accuracy | predicted origin == truth | cascading (also reported overall) | ≥ 80 % |
| Abstention | share of unknown cases answered UNKNOWN | unknown | ≥ 60 % |
| False abstention | share of known cases answered UNKNOWN | known + noisy + cascading | ≤ 15 % |
| Review on unknowns | share of unknown cases that ended awaiting_review | unknown | 100 % |
| Fix-action coverage | share of `key_fix_actions` matched by a fix step's action, where and how (keyword first; cosine only as a hand-checked fallback). Runs before 2026-12-01 were scored on the action alone | non-unknown | ≥ 70 % mean |
| Recall@5 / MRR | relevant doc IDs among the top 5 retrieved / mean 1 ÷ rank of the first relevant | cases with relevant docs | ≥ 0.80 / ≥ 0.60 |
| Citation validity | cited IDs that exist and were retrieved in the run ÷ all cited IDs | all | 100 % |
| Evidence presence | non-UNKNOWN reports with ≥ 1 valid citation | all | 100 % |
| Unsupported-claim rate | verifier-flagged claims per report after regeneration | reports where the verifier's LLM check ran | ≤ 0.2 |
| Run success | completed or awaiting_review without an unhandled error | all | ≥ 95 % |
| Schema validity | LLM outputs valid first try / after one repair | all LLM calls | ≥ 90 % / 100 % |
| Latency | p50 / p95, cache off, excluding rate-limit waiting | perf run | ≤ 25 s / ≤ 60 s |
| LLM calls per run | logical calls, including cache hits | all | mean ≤ 4, max ≤ 5 |
| Tokens per run | input + output + thinking | all | ≤ 18 k (25 k for runs before 2026-12-19) |
| Judged solution score | LLM-as-judge rubric 1 to 5 on 10 cases, 5 spot-checked by hand | sample | ≥ 3.5 |
| Calibration | observed accuracy per confidence bucket | all | reported, no target |
| Repeat agreement | incidents whose repeats all give the same category, origin, review decision, and the right category; confidence spread | incidents run more than once (`--repeat`) | reported, no target yet |
| Cost per run | tokens × paid list price of the model that answered (prices in `eval/metrics.py`, read 2026-12-24); the free tier costs nothing | runs whose models have a listed price | reported, no target |
| Planted errors caught | planted error flagged by the verifier ÷ checks that ran | stored reports the model wrote (`rca.eval.planted`) | reported, no target yet |

## Reading the numbers

- With 25 test incidents, one case moves a rate by 4 points, and a group like "unknown" holds about 4 cases. Every rate is reported as a count ("19/25") with a 95 % interval.
- Synthetic data is cleaner than production logs, so these results are an upper bound.
- The **no-LLM baseline** (`rca-eval --no-llm`: correlation plus the best KB match, the same code as the fallback report) is reported next to the full system, per difficulty. The gap is the LLM's measured contribution. It should show mostly on cascading, noisy, ambiguous and unknown cases.
- The unsupported-claim rate is the app's own fact check judging itself. The planted-error test says how far to trust it.
- Repeats of one incident are not independent cases. A report with repeats counts only the first run of each incident everywhere except under "Repeat runs".

## Repeat runs and planted errors

`--repeat N` runs each incident N times with the answer cache off, and stores repeat 2 onwards under its own ID (`it-<time>-r2-llm`). `--incidents` picks the incidents. The held-out test split can't be repeated.

`rca.eval.planted` takes stored reports the model wrote, damages a copy of each in one known way and gives it to the verifier the app uses:

| Planted | Checked by |
|---|---|
| a citation that was never shown; a category no retrieved document carries | code |
| an invented event; a service the evidence never mentions; a first error three hours early | model |
| a destructive fix step, once without a source and once citing a document that doesn't say it | model |
| controls: the report unchanged, and the report repeating its ticket title | model |

- The cited destructive step is always missed for now: the verifier drops flags on steps that cite a shown document (audit finding 6). A unit test records this.
- The planted errors are blunt and always the same, so the catch rate is an upper bound.
- Each report costs seven model calls, and a full set of repeats costs about four calls per run. The daily stop counts requests in one database, so add up by hand what other databases sent the same day.

## Reproduce

```
uv run rca-eval --split dev --limit 3      # smoke
uv run rca-eval --split dev                # tuning (before 13:30 IST)
uv run rca-eval --split test               # once, after freezing (after 13:30 IST)
uv run rca-eval --split test --no-llm      # baseline
uv run python -m rca.eval.retrieval_check --split dev   # search + baseline, no model calls
uv run rca-eval --split it --repeat 3 --incidents INC-2788,INC-2115    # same answer each time?
uv run python -m rca.eval.planted --eval-run <id> --limit 5            # errors the fact check notices
uv run python -m rca.eval.planted --eval-run <id> --no-llm             # its code checks only
```

Reports go to `reports/`, which git ignores. The runs behind them stay in the database only until the next re-seed.

## Regression check

Run this after every prompt, model or search change. `rca-eval` measures the system on a whole split; this asks one question about 29 fixed cases: did anything get worse than the accepted baseline?

```
uv run python -m rca.eval.regression                    # offline: no model or key, about 15 s
uv run python -m rca.eval.regression --mode live        # with the model, about 90 requests
uv run python -m rca.eval.regression --mode live --judge 5     # five extra requests, two more scores
uv run python -m rca.eval.regression --baseline reports/<earlier run>.json
uv run python -m rca.eval.regression --accept           # make this run the new baseline
```

To try another model, set `$env:LLM_MODEL_DEFAULT` for the one run. The exit code is 0 for passed, 1 for failed and 2 for incomplete, which covers a run of chosen `--cases` and one stopped by the daily quota.

| File | Holds |
|---|---|
| `src/rca/eval/regression_cases.toml` | the cases: input, expected answer, why the case is there, which features it covers |
| `config/regression.toml` | the limits per mode: fixed ones, and how much worse than the baseline a metric may get |
| `config/regression_baseline_<mode>.json` | the accepted run |
| `reports/regression_<time>_<mode>.md`, `.json` | what changed since the baseline (prompt versions and hashes, models, settings, data), every metric and every case |

| Cases | Number | What they cover |
|---|---|---|
| Incidents from the IT data | 16 | plain, noisy, cascading, look-alike, two faults at once, undocumented cause |
| Tickets written for this | 3 | no logs at all; a pasted log only, SEV1; orders to the model and private data in the ticket and the log |
| Failing providers | 6 | timeout, 429, a short outage, a cut-off answer, all of Gemini down, every provider down |
| Planted errors | 4 | false citation and ungrounded cause (code); invented event and unsafe step (live only) |

| Asked about | Measured by |
|---|---|
| Accuracy | `accuracy`, `origin_accuracy` |
| Relevance | `recall_at_5`, `mrr`: whether the right documents were found, and how high |
| Faithfulness | `faithfulness`: valid citations x sentences the fact check did not flag; `judge_groundedness` with `--judge` |
| Hallucinations | `hallucination_rate`, and `planted_caught` for how well the fact check notices them |
| Completeness | `completeness` (the report's parts), `fix_coverage` (the expected fix actions) |
| Latency | `latency_p50_s`, `latency_p95_s`, without rate-limit waiting |
| Provider fallback | `fallback_reliability`: the app's own gateway over scripted providers, on a clock that skips the waiting |

- **Offline says nothing about a prompt or a model.** It checks search, correlation, the evidence-only report, provider switching, masking and the code part of the fact check. The three look-alike cases fail there by design.
- `faithfulness` and `hallucination_rate` depend on the app's own fact check, which has blind spots and false alarms ("Repeat runs and planted errors").
- 19 analyses are few: one case moves `accuracy` by 0.05. The live limits allow for one case and were set from earlier evaluations, not from a run of these cases. The first live run met them all.
- It uses its own database, `rca_regression`, on the configured server, built on first use (30 s) and again when the generated data changes. No other database is changed. Requests sent today from the configured database count towards the daily stop; those from other test databases do not. It runs on the host, not in the API image.
- Changing a case makes the old baseline incomparable. The report says so, and only the fixed limits apply until a new baseline is accepted.
- Learned fixes are left out, as in `rca-eval`.

Offline baseline, 2026-12-24: accuracy 16/19, origin 18/19, recall@5 0.85, MRR 0.90, fix coverage 0.84, fallback 6/6, no hallucination, no leak.

First live run, 2026-12-24 (`regression_20261224T131804Z_live`, solution prompt v5): passed, and saved as the live baseline.

| | Live | Offline |
|---|---|---|
| Right cause / origin | 18/19, 19/19 | 16/19, 18/19 |
| Recall@5 / MRR | 0.85 / 0.90 | 0.85 / 0.90 |
| Fix coverage / completeness | 0.97 / 1.00 | 0.84 / 1.00 |
| Hallucinations / leaks | 0 / 0 | 0 / 0 |
| Planted errors caught | 4/4 | 2/2 |
| Fallback cases | 6/6 | 6/6 |
| Latency p50 / p95 | 11.6 / 20.6 s | 0.4 / 0.5 s |

- The miss is `noisy-mail-queue`, UNKNOWN instead of MQ_CONSUMER_LAG with both fix actions right: the incident missed in earlier evaluations too.
- All three look-alikes were right. 90 requests, 12 of them server errors from Gemini that were retried; the fallback model was never needed, so real switching was not seen.
- One run does not show how much the scores vary. The limits stay as they were.

## Results

### 2026-12-24: all 52 IT incidents, solution prompt v5

`it-20261224T083908Z-llm` and `it-20261224T090052Z-nollm`, in a throwaway database with the cache off, uncommitted code on top of `915edb3`. 248 requests for 221 answers, because Gemini returned 27 errors that were retried; one run used the fallback model. This covers the nine incidents missing on 2026-12-23; all nine were right.

| All 52 incidents | Full system | No-LLM baseline | Full system, 2026-12-19 |
|---|---|---|---|
| Top-1 (known + noisy + cascading) | 35/36 | 30/36 | 36/36 |
| Top-1 incl. ambiguous | 43/44 | 37/44 | 43/44 |
| Origin, all | 52/52 | 49/52 | 51/52 |
| Unknowns left as UNKNOWN | 8/8 | 8/8 | 8/8 |
| Fix-action coverage | 0.95 | 0.84 | 0.94 |
| Recall@5 / MRR | 0.85 / 0.90 | 0.85 / 0.90 | 0.85 / 0.89 |
| Citation validity | 1.00 | 1.00 | 1.00 |
| LLM calls per run, mean / max | 4.2 / 5 | 0 | 4.1 (mean) |
| Latency p50 / p95, excl. rate-limit wait | 19.2 / 32.4 s | 0.4 / 1.1 s | 8.5 / 14.3 s |

- The one miss is INC-2788 again: right origin, summary and fix steps, but UNKNOWN instead of MQ_CONSUMER_LAG. The model first said CREDENTIAL_ATTACK, the check refused it, and the second answer was UNKNOWN at 0.95. The page shows that as **High** confidence next to "Cause not found". It went to review.
- 31 of 52 reports went to review. No wrong answer finished without one.
- In 8 of 52 reports a check under "How to confirm it's fixed" contains a raw reference such as `[kb:KI-106#c3]`. Removed in code since the same day, and an UNKNOWN answer is now capped at 0.5; this run is from before both.
- Latency includes the retries of Gemini's errors, so do not compare it with 2026-12-19.

**Shop data, no-LLM baseline** (`dev-20261224T090052Z-nollm`, `test-20261224T090149Z-nollm`). The held-out split was not run with the model: that needs a clean commit.

| | Dev | Dev, 2026-12-01 | Test | Test, 2026-12-01 |
|---|---|---|---|---|
| Right cause | 13/13 | 13/13 | 21/21 | 21/21 |
| Origin | 15/15 | 15/15 | 25/25 | 25/25 |
| Fix-action coverage | 0.96 | 0.96 | 0.88 | 0.88 |
| Recall@5 | 0.86 | 0.92 | **0.72** (target 0.80) | 0.90 |
| MRR | 1.00 | 1.00 | 1.00 | 1.00 |

- Recall fell with the retrieval change of 2026-12-17, which was not measured on the shop data then: the slot kept for a text-only match always pushed out the last result, often the only chunk of a relevant document. The longer query of the same day made no difference. Causes and origins did not suffer.
- Fixed the same day: the slot now takes the place of a second chunk of a document that is listed already. The change was chosen on dev and IT, then the test split was run once (`dev-20261224T092703Z-nollm`, `test-20261224T092728Z-nollm`, `it-20261224T092703Z-nollm`):

| Recall@5, no-LLM | Before | After |
|---|---|---|
| Dev | 0.86 | 0.90 |
| Test | 0.72 | 0.88 |
| IT | 0.85 | 0.89 |

- On IT five incidents improved and none got worse. MRR, causes, origins and fix coverage are the same as before on all three. The model has not been run with this change.

### 2026-12-23: after the audit fixes AI-01 to AI-04 (43 of 52 incidents)

**Incomplete.** The same 52 incidents as on 2026-12-19, in the test database with the cache off, working tree on top of `c85df16`. `it-20261223T093235Z-llm` lost its last 18 incidents when the network dropped. `it-20261223T095239Z-llm` repeated 9 of them before the daily stop at 250 requests. The table uses those 34 + 9 incidents and the 2026-12-19 answers for the same 43. The top-1 of 27/44 in the first run's own report counts the lost incidents as misses.

| On the same 43 incidents | 2026-12-23 | 2026-12-19 |
|---|---|---|
| Top-1 (known + noisy + cascading) | 30/31 | 31/31 |
| Top-1 incl. ambiguous | 35/36 | 35/36 |
| Origin, all | 43/43 | 42/43 |
| Unknowns left as UNKNOWN | 7/7 | 7/7 |
| Fix-action coverage | 0.99 | 0.96 |
| Recall@5 / MRR | 0.84 / 0.89 | 0.84 / 0.88 |
| Citation validity | 1.00 | 1.00 |
| Sent to review | 25 | 21 |
| LLM calls per run, mean / max | 4.2 / 5 | 4.1 / 5 |
| Tokens per run, mean | 8,277 | 7,935 |
| Latency p50, excl. rate-limit wait | 16.4 s | 8.5 s |

- The no-LLM baseline on all 52 is unchanged: 37/44 (`it-20261223T094903Z-nollm`).
- INC-2897, INC-2737, INC-2270, INC-2996, INC-2513, INC-2781, INC-2183, INC-2520 and INC-2935 were run on 2026-12-24.
- One incident got worse and one better. INC-2788 (mail queue filled by a phishing campaign) was right before. It now has the right summary, evidence and fix steps but the category CREDENTIAL_ATTACK, which the grounding check turned into UNKNOWN and sent to review. A repeat the same day also gave UNKNOWN. The prompts and the knowledge base (KI-121 to KI-128) both changed since 2026-12-19, so the cause is not known. INC-2004, the one miss of 2026-12-19, is now right.
- Four more reviews. INC-2643 and INC-2349 had a claim flagged; their second check was skipped because the five calls were used, so a person decides. INC-2433 was answered by the fallback model at 0.60. INC-2788 is described above. All but INC-2788 had the right cause.
- The fact check flagged a claim in 6 of 43 runs. At least one was a false alarm: INC-2643's claim repeats the ticket, and the fact check is not shown the ticket. Whether AI-03 caused these is not known, because the check's own verdict is not stored.
- Latency was measured while Gemini was returning server errors that had to be retried, so the two days are not comparable.

### Accuracy per confidence level (2026-12-23)

The page shows Low (under 0.6), Medium and High (0.9 or more) in place of a percentage. Counted from recorded runs; no new model calls.

| Level | IT, 2026-12-23 (43) | IT, 2026-12-19 (52) | Test split, 2026-12-01 (25) | To review, of all 120 |
|---|---|---|---|---|
| High | 32/32 | 40/41 | 20/20 | 33 of 93 |
| Medium | 2/2 | 2/2 | none | 4 of 4 |
| Low | 8/9 | 9/9 | 5/5 | 23 of 23 |

- The level does not separate right from wrong answers here. Almost every answer is right, and 20 of the 23 Low ones are UNKNOWN, which was the right answer for 19 of them. Read Low as "cause not found, or thin evidence".
- The two IT columns are largely the same incidents, so they are not independent.
- A review trigger for a second relevant document that names another cause was considered and not added. Of the 18 reports of 2026-12-23 that finished without review it would have sent 9 to a person. All 9 were right, and no wrong answer in these 120 had finished without review. Look at it again with reviews from real use.
- Scores, caps and review rules did not change, so neither did accuracy or the review rate. The dev split was not run again.

### 2026-12-19: 15 days of IT data, and ten new problem types

**The 15-day data (52 incidents, cache off).** `it-20261219T115140Z-llm` and `it-20261219T121022Z-nollm`, working tree on top of `f346ac3`, 226 requests, no fallback model.

| Metric | Full system | No-LLM baseline |
|---|---|---|
| Top-1 (known + noisy + cascading) | 36/36 | 30/36 |
| Top-1 incl. ambiguous | 43/44 | 37/44 |
| Origin, all | 51/52 | 50/52 |
| Unknowns left as UNKNOWN | 8/8 | 8/8 |
| Fix-action coverage | 0.94 | 0.82 |
| Recall@5 / MRR | 0.85 / 0.89 | 0.85 / 0.89 |
| Latency p50 / p95, excl. rate-limit wait | 8.5 / 14.3 s | 2.9 / 4.1 s |
| LLM calls per run, mean | 4.1 (target 4) | 0 |

The one miss is INC-2004 (ambiguous, two faults at once): TLS_CERT_EXPIRED at 0.95 instead of AUTH_KEY_MISMATCH. It went to review.

**Ten new problem types**, run in a separate database, first with the knowledge base as it was and then with their eight new known issues (KI-121 to KI-128). Two have no document on purpose. Per-incident results: `reports/eval_new_problem_types_20261219.txt`.

| On the ten new incidents, with the model | Without the new documents | With them |
|---|---|---|
| Right cause (8 with a solution) | 0/8, all answered UNKNOWN | 7/8 |
| Fix-action coverage (the same 8) | 0.44 | 1.00 |
| Origin | 10/10 | 10/10 |
| Hidden causes left as UNKNOWN | 2/2 | 2/2 |

- Documents are what adds coverage. Without them the assistant found the failing service and said it did not know the cause; it invented nothing.
- The miss: INC-2395, a DNS record removed by a config change, was answered DNS_FAILURE at 0.98 instead of BAD_CONFIG_DEPLOY, with both fix steps right. The two categories overlap here, but the confidence is too high.
- These cases are easy. Each has its own error code, and the no-LLM baseline also gets all 8 right with the documents. They show coverage and say little about harder reasoning.
- Older cases: the baseline on all 62 incidents (`it-20261219T122521Z-nollm`) is 45/52, still 7 misses, so no sign that the new documents mislead it. Adding incidents reshuffles the dataset, so this is not the same 52 incidents. The full system has not been run on all 62.

### Internal IT dataset, harder version (2026-12-17)

Four look-alike scenarios were added (docs/IT_DATASET.md): their error codes match a different known issue, and the real cause is in a code-less origin message, a change event or a side signal. 9 of the 52 incidents are look-alikes. Eval runs `it-20261216T233248Z-nollm` (all 52) and `it-20261216T233331Z-llm`. The model run **stopped at 42 incidents** when the daily quota ran out: the reseed had emptied the local request counter while Google had already counted the first IT run, so 544 requests were sent for 180 answers and 22 runs used the fallback model. Compare on the 42 both runs finished.

| On the 42 incidents both finished | Full system | No-LLM baseline |
|---|---|---|
| Look-alikes, right category | 4/7 | 0/7 |
| Other named causes, right category | 27/28 | 28/28 |
| Unknown causes left as UNKNOWN | 7/7 | 7/7 |

Over all 52, the baseline's top-1 fell from 42/44 to 36/44 and its origin accuracy from 50/52 to 49/52.

What the harder run shows about the application:

- The model reads plain-language evidence that code matching cannot. Both certificate look-alikes (RADIUS and directory) were right in all four runs, while the baseline chose the shared-secret or connection-pool document every time.
- Retrieval only finds a document through shared error codes or words in the query. For the firewall inspection case, KI-120 never reached the top five (Recall@5 = 0 in both runs). The query is built from the codes (FW-5040, PROXY-5020) and the ticket title, and nothing added "TLS inspection" from the firewall's change event or its CPU warnings. The model then blamed the internet provider, once at 0.90 confidence, though it listed BAD_CONFIG_DEPLOY as an alternative.
- A right diagnosis can end as UNKNOWN. In INC-2433 (DHCP partner down) the summary and both fix steps were right and came from KI-116, but the report cited only log lines, so the category fell to UNKNOWN. In INC-2162 (directory pool reset by a config change) the summary was right and cited KI-115, but the answer was UNKNOWN with DB_POOL_EXHAUSTION missing from the alternatives, apparently undecided between the pool and the config change. Both went to review.
- The quota guard did not survive a reseed (fixed 2026-12-19: a reseed keeps today's count). The local daily counter restarts at zero, so the second run kept sending requests Google refused (544 sent for 180 answered) until the stop at 90 % finally triggered.
- Latency p50 41 s and p95 110 s, over the 25 s / 60 s targets, mostly time spent on 429 retries and the fallback model (see the previous point).
- An injection hidden among code-less warnings is not counted. Log analysis shows one sample message per (service, level, code) group, so a planted line inside a group of ordinary code-less warnings is never examined. It never reaches a prompt (TC-19 passes), but the injection count misses it, and TC-17 now fails on INC-2183 for that reason. (Fixed since: every distinct warning and error message is checked, and TC-17 passes.)

### Internal IT dataset, first version (2026-12-17)

`uv run rca-eval --split it` (eval run `it-20261216T225436Z-llm`) and `--no-llm` (`it-20261216T225322Z-nollm`) on all 52 IT incidents, working tree on top of `f346ac3`, same model, τ and budgets as before. 256 requests were sent for 218 logical requests; 2 runs used the fallback model.

| Metric | Full system | No-LLM baseline | Target |
|---|---|---|---|
| Top-1 (known + noisy + cascading) | 36/36 | 36/36 | ≥ 70 % |
| Top-1 incl. ambiguous | 43/44 | 42/44 | |
| Origin, all | 51/52 | 50/52 | |
| Abstention on unknowns | 8/8 | 8/8 | ≥ 60 % |
| Fix-action coverage | 0.95 | 0.95 | ≥ 0.70 |
| Recall@5 / MRR | 0.90 / 0.98 | 0.90 / 0.98 | ≥ 0.80 / ≥ 0.60 |
| Unsupported claims per report | 0.00 | n/a | ≤ 0.2 |
| Schema valid first try | 218/218 | n/a | ≥ 90 % |
| Sent to review | 26/52 | 52/52 | |
| Latency p50 / p95 | 21.4 / 34.7 s | 0.8 / 1.1 s | ≤ 25 / ≤ 60 s |
| LLM calls per run, mean / max | 4.2 / 5 | 0 | ≤ 4 / ≤ 5 |

What this run shows about the application:

- The IT incidents are too easy to separate the model from the baseline. Every non-ambiguous incident has its own error code that points at one document, so code-boosted search alone gets them right. The model's measurable gain is one ambiguous incident (INC-2542) and 26 fewer reviews; its other value (readable reasoning, specific fix steps, a clock check suggested for an UNKNOWN case without inventing a source) shows only when the reports are read.
- When two faults overlap, the louder one wins. INC-2480 (print spooler leak, with a concurrent MFA provider slowdown) was answered THIRD_PARTY_TIMEOUT at 0.85, with MEMORY_LEAK_OOM only as an alternative. The run was sent to review, so a person would catch it, but the confidence is too high for a wrong answer.
- Confidence is bunched at the top: 40 of 52 reports are at 0.90 or more. All 40 were right here, so this is not yet a calibration fault, but the scale says little.
- Mean model calls per run is 4.2, over the 4.0 target (hard limit 5 held). Latency p50 is close to its 25 s target, mostly time waiting on the rate limiter.
- INC-2542's fix was merged into one paraphrased step ("verify and align the RADIUS shared secret on both sides"), which is correct but scores as a miss under the keyword rule.

### Day 2: retrieval and deterministic baseline, dev split (no LLM)

`uv run python -m rca.eval.retrieval_check --split dev`. Seed 42, medium scale, 15 dev incidents, no LLM calls.

| Date | Change | Recall@5 | MRR | Origin | Baseline category | Top cosine: known min / unknown max |
|---|---|---|---|---|---|---|
| 2026-11-28 | τ = 0.70 (initial) | 0.96 | 0.96 | 15/15 | 13/15 | 0.726 / 0.742 |
| 2026-11-28 | τ = 0.80 | 0.96 | 0.96 | 15/15 | 15/15 | 0.726 / 0.742 |
| 2026-11-28 | + known-issue tie-break bonus 0.005 | 0.94 | 1.00 | 15/15 | 15/15 | 0.726 / 0.742 |

What this says:
- **Origin detection is solid on dev (15/15)**, including the cases built to fool it: a cache with no error of its own (latency rule), OOM-killed pods (blame-following), an external provider with no logs (catalogue `points_to`), and a hung worker pool (latency rule).
- τ had to move from 0.70 to 0.80. At 0.70 the two dev "unknown" (deadlock) incidents passed the relevance gate on cosine alone (0.742) and the baseline answered DB_POOL_EXHAUSTION. Every known case passes on an exact code match, so cosine is only trusted above the unknowns.
- The known-issue bonus puts the curated answer first (MRR 1.00) at the cost of one relevant postmortem falling out of the top 5 in one incident.
- Caveat: the no-LLM baseline already scores 15/15 on dev categories. On clean synthetic data the knowledge base plus exact codes do most of the work, so the LLM's measurable contribution is expected mainly on the test split's ambiguous, noisy and unknown cases and in report quality (reasoning, alternatives, fix wording). The Day 4 report states this either way.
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
- About 12 s of each later run is the token bucket pacing back-to-back runs at 12 requests a minute (80 % of 15 RPM). Model time was 6 to 12 s per run.
- The ambiguous case came back at 0.95. Ambiguous cases should usually carry alternatives and lower confidence; watch calibration on the test split.
- Dev incidents, used during development: a smoke check, not an evaluation result.

### Day 4: test split, full system (the reported result)

`uv run rca-eval --split test --judge 10`, run once at commit `18de195` (eval run `test-20261128T182957Z-llm`), `gemini-3.5-flash-lite`, τ = 0.80, solution prompt v1. The no-LLM baseline ran on the same 25 incidents (`--no-llm`).

| Metric | Over | Full system | No-LLM baseline | Target |
|---|---|---|---|---|
| Top-1 (strict) | known + noisy + cascading | **17/17** (95 % CI 82 to 100 %) | 17/17 | ≥ 70 % |
| Top-3 | all but unknown | **21/21** (85 to 100 %) | 21/21 | ≥ 85 % |
| Origin accuracy | cascading / all | **6/6** / **25/25** | 6/6 / 25/25 | ≥ 80 % |
| Abstention | unknown | **4/4** (51 to 100 %) | 4/4 | ≥ 60 % |
| False abstention | known + noisy + cascading | **0/17** (0 to 18 %) | 0/17 | ≤ 15 % |
| Review on unknowns | unknown | **4/4** | 4/4 | 100 % |
| Reports sent to review | all | 8/25 | 25/25 | n/a |
| Fix-action coverage, automatic (keyword) | all but unknown | 0.57 | 0.83 | ≥ 0.70 |
| Fix-action coverage, hand-checked | all but unknown | **0.74** (11 of 42 actions missing) | n/a | ≥ 0.70 |
| Recall@5 / MRR | cases with relevant docs | 0.89 / 1.00 | 0.89 / 1.00 | ≥ 0.80 / ≥ 0.60 |
| Citation validity (model output) | all | **1.00** | 1.00 | 1.00 |
| Evidence presence | named categories | 21/21 | 21/21 | 100 % |
| Run success | all | 25/25 | 25/25 | ≥ 95 % |
| Schema valid first try / after repair | 98 requests | 98/98 / 98/98 | n/a | ≥ 90 % / 100 % |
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

### Second test run (2026-12-01)

Run with the owner's approval, to measure the fixes made after Day 4 on the held-out split. Commit `36b38d5`, clean tree: `uv run rca-eval --split test --allow-rerun` (eval run `test-20261201T110612Z-llm`) and `--no-llm` (`test-20261201T111420Z-nollm`). Same model, τ and budgets as Day 4. Since Day 4, the solution sees the best document's Resolution section (prompt v3), the log wording is plain English, the competing-evidence review trigger exists, and the four workflow bugs from docs/history/IMPROVEMENT_REPORT.md are fixed. The cache was on, but no test prompt had been cached for this code, so 99 requests were sent for 96 logical requests.

Fix coverage is now scored on each step's action, where and how (`eval/scoring.py`, since 2026-12-01). Scoring the action alone missed correct steps that name the service or the concrete change only in `where` or `how`. The action-only score is given next to it so that the result can be compared with Day 4.

| Metric | Over | Full system | No-LLM baseline | Day 4 full system / baseline |
|---|---|---|---|---|
| Top-1 / top-3 | known + noisy + cascading / all but unknown | **17/17** / **21/21** | 17/17 / 21/21 | 17/17 / 21/21 |
| Origin accuracy | all | **25/25** | 25/25 | 25/25 / 25/25 |
| Abstention / review on unknowns | unknown | **4/4** / **4/4** | 4/4 / 4/4 | 4/4 / 4/4 |
| Fix-action coverage, action only (Day 4 rule) | all but unknown | **0.88** | 0.83 | 0.57 / 0.83 |
| Fix-action coverage, action + where + how | all but unknown | **0.93** | 0.88 | n/a |
| Reports sent to review | all | 10/25 | 25/25 | 8/25 / 25/25 |
| Ambiguous incidents sent to review | ambiguous | 2/4 | 4/4 | 0/4 / 4/4 |
| Recall@5 / MRR | cases with relevant docs | 0.90 / 1.00 | 0.90 / 1.00 | 0.89 / 1.00 |
| Citation validity · unsupported claims | all · 20 checked reports | 1.00 · 0.00 | 1.00 · n/a | 1.00 · 0.00 |
| Latency p50 / p95, excl. rate-limit wait | all | 9.1 s / 13.3 s | 3.6 s / 5.8 s | 6.7 s / 36.5 s |
| LLM calls per run, mean / max · tokens mean / max | all | 4.0 / 5 · 7 595 / 10 866 | 0 | 3.9 / 5 · 6 499 / 8 176 |

- The model now does better than the baseline on fix steps under both rules: 0.88 against 0.83 with the Day 4 rule, and 0.93 against 0.88 with the full step. Under the same rule, the model's score rose from 0.57 to 0.88. That gain comes from the Resolution fix, not from the scorer. The full-step rule adds about 0.05 to both systems.
- Remaining misses of the full system: *restore DB_POOL_MAX* (INC-2235; the step says "set DB_POOL_MAX back to 50"), and *extend broker volume* in both DISK_FULL incidents (INC-2966, INC-2218). Baseline: the same three, plus *free broker disk space* in both DISK_FULL incidents.
- Two more ambiguous incidents go to review (INC-2864, INC-2787) through the competing-evidence trigger added after Day 4. INC-2470 and INC-2825 still finish unreviewed, as noted in TASK.md.
- Latency is not directly comparable. The model's p95 fell to 13.3 s because no request needed retrying this time. The baseline ran right after the model run on the same host.
- This is the test split's second use. It was looked at after Day 4 and the fixes were checked on dev first, so read these numbers as a confirmation, not as a fresh held-out result.

### What the numbers say

The bullets below describe the Day 4 run. The second test run (above) updates two of them: fix coverage now meets the target, and the full system does better than the baseline on fix coverage (0.88 against 0.83 under the same rule). Top-1 still ties at 17/17.

- Every metric target is met except automatic fix coverage (0.57; a hand check puts it at 0.74).
- One success criterion is not met: the full system does not beat the no-LLM baseline. REQUIREMENTS.md (spec §8.2) asks for it to be better on top-1 and on fix coverage. Top-1 ties at 17/17, and automatic fix coverage is lower (0.57 against the baseline's 0.83). What is being done: the fix-coverage gap had one cause (the model never saw the Resolution section the baseline copies), fixed after this run and checked on dev (see the error analysis). The second test run, above, confirmed it. Top-1 cannot rise above 17/17 here, so showing a gain over the baseline on it needs incidents where exact error codes and the knowledge base are not enough: real logs, in the pilot.
- On this data the model does not improve the category or the origin. The deterministic baseline also scores 17/17 and 25/25: exact error codes, trace-based correlation and the knowledge base do that work. What the model adds is calibration and explanation: it sent 8 of 25 reports to review where the baseline (confidence capped at 0.4) sends all 25, and its reports carry reasoning and alternatives. Synthetic logs are cleaner than real ones, so this split between baseline and model will look different on real incidents.
- Where the model was worse: fix steps. The baseline copies the matched document's Resolution section; the model never saw that section (see the error analysis) and wrote fixes from fragments and general knowledge.
- Calibration is too confident on ambiguous cases: 0.95 on all four, none reviewed (see the error analysis). Every answer in the run was right, so the calibration table below cannot show over-confidence directly; it shows that confidence sits at two levels, 0.50 for abstentions and 0.95 for named causes.

Calibration, test split (final confidence after the caps; recomputed on 2026-11-29 from the recorded run):

| Confidence | n | Right (top-1) | Mean confidence | Sent to review |
|---|---|---|---|---|
| 0.0 to 0.4 | 0 | n/a | n/a | n/a |
| 0.4 to 0.6 | 4 | 4/4 | 0.50 | 4/4 |
| 0.6 to 0.9 | 0 | n/a | n/a | n/a |
| 0.9 to 1.0 | 21 | 21/21 | 0.95 | 4/21 |

The verifier's LLM check ran on 22 reports and flagged no unsupported claims (rate 0.00, target ≤ 0.2). Schema validity was 98/98 logical requests on the first try, with no repairs, from 100 physical requests (two server errors were retried). Reports written after 2026-11-29 include both tables; the earlier report counted schema validity per row, which only differs when a repair happens.

### After the fixes: dev split, live, cache off (2026-11-29)

`LLM_CACHE_ENABLED=false uv run rca-eval --split dev` on the working tree after the limit, routing and review fixes (eval run `dev-20261129T121711Z-llm`, commit `9b1abf1` plus uncommitted changes, so not a frozen result). It doubles as TC-25: 15 runs, none served from the cache.

| Metric | Result | Target |
|---|---|---|
| Top-1 / top-3 / origin | 11/11 · 13/13 · 15/15 | ≥ 70 % · ≥ 85 % · ≥ 80 % |
| Abstention / review on unknowns | 2/2 · 2/2 | ≥ 60 % · 100 % |
| Ambiguous incidents sent to review | **2/2** (INC-2324: competing evidence, a gateway change; INC-2672: SEV1 and competing evidence) | TC-06 |
| Fix-action coverage, automatic | 0.69 | ≥ 0.70 |
| Citation validity · unsupported claims | 1.00 · 0.00 over 12 checked reports | 1.00 · ≤ 0.2 |
| Schema valid first try | 61/61 logical requests, 61 physical requests, no repairs | ≥ 90 % |
| Latency p50 / p95, excl. rate-limit wait | **8.4 s / 10.2 s** | ≤ 25 s / ≤ 60 s |
| LLM calls per run, mean / max | 4.1 / 5 | ≤ 4 / ≤ 5 |
| Tokens per run, mean / max | 7 158 / 9 645 | ≤ 25 000 |
| Retrieval (`search_kb`) p50 / p95 | 250 ms / 354 ms | ≤ 300 ms |

- The review trigger works live. INC-2324, which finished unreviewed at 0.99 in the previous dev run, now waits for review because of the second change; no other incident changed status. Categories and origins are the same as before.
- TC-25 passes as written: cache off, p95 10.2 s.
- Two numbers just over target, both also over in earlier dev runs: mean LLM calls 4.1 (one regeneration and two query expansions in 15 runs) and retrieval p95 354 ms (215 ms on the test run; this run started right after Docker Desktop was restarted). Neither breaks a hard limit.
- Automatic fix coverage is unchanged at 0.69; the hand check is the deciding number (see the error analysis).

### Plain-English log wording (2026-11-29)

The generator's log and error messages were rewritten so a person can read them without knowing the stack, for example `Timeout acquiring DB connection after 5000ms (pool active=10/10, waiting=37)` became `Could not get a database connection within 5000 ms: the connection pool is full (10 of 10 in use) and 37 requests are waiting`. Codes, timestamps, trace IDs, labels and the incident split are unchanged: the regenerated `raw/logs.jsonl` differs from the old one only in the `message` field, and four knowledge-base documents changed only where they quote a message (KI-002, KI-006, KI-007, KI-008).

Checked without the model (no quota spent):

| Check | Before | After |
|---|---|---|
| Retrieval check, dev: Recall@5 / MRR / origin / baseline category | 0.94 / 1.00 / 15/15 / 15/15 | 0.94 / 1.00 / 15/15 / 15/15 |
| Top cosine: known min / unknown max | 0.726 / 0.742 | 0.740 / 0.722 |
| No-LLM baseline, dev (`dev-20261129T174928Z-nollm`) | same categories, origins, confidence and fix steps | INC-2253 recall 0.33 → 0.67, nothing else changed |

- The first draft of the wording lost one relevant document in two places: `Container was killed because it ran out of memory` pushed PM-2025-008 out of INC-2842's top 5, and dropping the word "pool" from the PAY-4012 line lost the pool runbook RB-DB-02. Both lines were reworded, and every scenario's origin message was then searched with the old and the new wording under each ticket title: no title finds fewer relevant documents than before.
- Unknown incidents now sit further below τ = 0.80 (top cosine 0.722, was 0.742), so the gap between known and unknown cases widened.
- The frozen test run (`18de195`) and the live dev runs above used the old wording. Their numbers stand as recorded; the first run with the model on the new wording was on 2026-11-30, on 5 dev incidents, and the second test run (2026-12-01) used it too.

### Detailed fix steps in the knowledge base (2026-11-30)

The 14 known issues and 12 runbooks now write their Resolution as numbered steps with Where, How and Check; postmortems and the other documents are byte-identical. The action wording of each step is the old one-line resolution's, so the keyword fix-coverage score compares like with like. Checked without the model:

| Check | Before | After |
|---|---|---|
| Retrieval check, dev: Recall@5 / MRR / origin / baseline category | 0.94 / 1.00 / 15/15 / 15/15 | 0.92 / 1.00 / 15/15 / 15/15 |
| No-LLM pass over all 40: category, origin, status | n/a | unchanged on every incident |
| No-LLM baseline, dev: fix coverage, category, origin, confidence | n/a | unchanged on every incident |
| Recall@5 through the graph, dev / test | 0.936 / 0.889 | 0.897 / 0.881 |

Recall moves only at the fifth place, among postmortems that share an error code with longer Resolution chunks: three incidents gained a relevant document (INC-2235, INC-2323, INC-2864) and four lost one (INC-2217, INC-2599, INC-2795, INC-2842). MRR stays 1.00 and recall stays above the 0.80 target.

**Live check of solution prompt v3** (`dev-20261129T201829Z-llm`, the first 5 dev incidents, cache cold for v3): 5/5 categories and origins right; every one of the 15 fix steps has where, how and check filled in, copied from the matched document's Resolution, and every `source_ref` is that document's Resolution chunk. 21 requests, all 21 answers schema-valid on the first try, no repairs, no fallback model; 4.2 calls per run (max 5); p50 / p95 7.6 s / 8.0 s excluding rate-limit wait. Not a frozen result: 5 dev incidents, uncommitted code.

### Fact check on fix steps of the model's own (2026-12-17)

`uv run rca-eval --split dev` on the working tree after batch 1 (eval run `dev-20261216T204546Z-llm`, commit `f346ac3` plus uncommitted changes, so not a frozen result), against the dev run earlier the same night (`dev-20261216T184524Z-llm`). The verifier now also checks UNKNOWN reports and fix steps without a document source (prompt `verifier` v2).

- Top-1, top-3, origin, abstention, fix coverage, Recall@5, MRR and citation validity are unchanged: all at the earlier values.
- The verifier's model check ran on 15 of 15 reports, up from 11; unsupported claims stayed at 0.00 per report.
- Review rate is unchanged at 6 of 15 (known 1, noisy 1, ambiguous 2, unknown 2). No step was flagged: across the 15 reports only one step had no document source (INC-2736, an unknown case), and the check found it backed by the evidence. INC-2406 went to review for the existing reason, a category no retrieved document carries.
- Calls per run stayed at 4.1 mean and 5 max; INC-2406 used 5 instead of 4.
- This run had the cache on and the earlier one did not, so latency (13.7 s against 24.5 s at p50), tokens and the 51 requests sent are not comparable between the two.

On this clean synthetic data the model rarely writes a step of its own, so the wider check costs almost nothing and changes no result. Its value is on real incidents with no matching document, which the dev split barely covers.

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

**Ambiguous incidents are not flagged (TC-06 fails on the frozen run).** All four ambiguous test incidents got the primary category right, with an alternative listed, but at confidence 0.95 and without a review. Correlation found a single origin in each, so no confidence cap applied, and nothing else in the pipeline detected that two causes were plausible.

*Fix (2026-11-29, after the test run):* a **competing-evidence** review trigger. A named category goes to review when the change analyser lists a second, low-relevance change on a failing service, or when a service outside the origin's failure chain logs a non-benign error code. It follows the dataset's definition of an ambiguous incident (a fault plus an unrelated deploy, or two concurrent faults), not test outcomes, but the test runs were looked at while building it, so the replay below is a consistency check, not a held-out result. Replayed on the recorded runs of all 40 incidents, it flags 4 of the 6 ambiguous ones (INC-2324, INC-2672 dev; INC-2864, INC-2787 test) and none of the other 34. INC-2470 and INC-2825 show no second change or fault in anything the assistant reads, so they still finish without review. It adds review requests only; categories, origins and confidence are unchanged (the dev no-LLM baseline gives identical answers).

**Alternatives that restate the answer.** INC-2787 and INC-2763 listed their own category and origin again as an "alternative". The mapping now drops an alternative that repeats the answer's category and origin (commit after `1f06a49`; a unit test covers it). This changes no metric: top-3 already counts the answer itself.

**Confirmed on test.** The second test run (2026-12-01, above) shows the fix on the held-out split. It is reported next to the first run and does not replace it.
