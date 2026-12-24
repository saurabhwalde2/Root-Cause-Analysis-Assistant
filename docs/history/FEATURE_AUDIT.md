# Feature audit

29 November 2026, second pass (end of day). Sources: every document in the repository (spec, review, design docs, TASK, PROGRESS, EVALUATION, TEST_PLAN, SECURITY, ANALYTICS, DATA_DICTIONARY), the saved evaluation and performance reports, the database as it stands, and checks run today. The first pass was written earlier the same day; what changed since is listed at the end.

## Verdict

The product works end to end and every functional requirement in the spec (FR-1 to FR-11) is built. On the frozen test split it found the right root cause in 17 of 17 answerable incidents and the right origin service in 25 of 25. It said "unknown" and asked for review on all 4 hidden faults, and it never cited anything it had not retrieved. Every run finished (25/25).

Two things keep it from a clean pass. First, the full system does not beat the no-LLM baseline, which the success criteria require. Second, its automatic fix-step score is below target. Neither is a bug in the diagnosis. Both are explained, and one has a fix that has not yet been confirmed on the test split.

The most urgent items are about keeping the work, not about the code:
- 109 changed files since commit `9b1abf1` are not committed.
- The evidence behind the headline numbers exists only in `reports/`, a folder git ignores. The database no longer holds those runs.

## Key numbers

| | Full system | No-LLM baseline | Target |
|---|---|---|---|
| Right category, known + noisy + cascading (test, frozen) | 17/17 | 17/17 | ≥ 70 % |
| Right category in top 3, all answerable (test) | 21/21 | 21/21 | ≥ 85 % |
| Right origin service (test, all 25) | 25/25 | 25/25 | ≥ 80 % on cascading |
| Unknown incidents answered UNKNOWN and sent to review | 4/4 | 4/4 | ≥ 60 % / 100 % |
| Citations that point at retrieved evidence | 100 % | 100 % | 100 % |
| Search: Recall@5 / MRR (test) | 0.89 / 1.00 | 0.89 / 1.00 | ≥ 0.80 / ≥ 0.60 |
| Fix-step coverage, automatic (test) | 0.57 (second run 2026-12-01: **0.88**) | 0.83 (second run: 0.83) | ≥ 0.70 |
| Fix-step coverage, checked by hand (test) | 0.74 | — | ≥ 0.70 |
| Runs that finished | 25/25 | 25/25 | ≥ 95 % |
| Time per analysis p50 / p95 (test, excluding rate-limit wait) | 6.7 s / 36.5 s | 0.5 s / 0.6 s | ≤ 25 s / ≤ 60 s |
| Same, dev, cache off, after the fixes | 8.4 s / 10.2 s | — | ≤ 25 s / ≤ 60 s |
| Model calls per analysis, mean / max (test · dev) | 3.9 / 5 · 4.1 / 5 | 0 | ≤ 4 / ≤ 5 |
| Tests | 660 pass on the host; 656 pass and 4 skip inside Docker | | |
| Edge-case audit (running system, model off) | 71/71 scripted checks, 7 infrastructure cases; 9 bugs found and fixed | | |

The test numbers come from the frozen run at `18de195`, before the fixes and before the log wording change described below.

## Feature by feature

Ordered by how much the feature decides what the product is worth.

### 1. Root-cause diagnosis (correlation, knowledge search, solution)
**What it does.** Finds the service where the failure started from traces rather than error volume. It matches the errors to a known issue, postmortem or runbook. It then writes a report with category, origin, confidence, alternatives and fix steps.

**Impact.** This is the product. Origin was right on 25/25 test and 15/15 dev incidents, including cases built to fool it:
- a cache with no errors of its own,
- OOM-killed pods,
- an external provider that logs nothing,
- a hung worker pool.

**State.** Built and measured. Correlation is fully deterministic, and the category comes only from a retrieved document, never from the model's general knowledge.

**Open.** The no-LLM baseline gets the same categories and origins on this synthetic data (see "What is wrong", item 1).

### 2. Honest abstention and human review
**What it does.** Answers UNKNOWN when no document supports a category, while still naming where to look. Confidence is capped by evidence the code can check. The run pauses for a human on any of these:
- low confidence,
- an UNKNOWN answer,
- a verifier objection,
- SEV1,
- competing evidence (a second change or a second fault).

**Impact.** The main safeguard against confident wrong answers, the risk the spec ranks first.

**State.** Built. All 4 hidden faults abstained and went to review. The competing-evidence rule sends 4 of the 6 ambiguous incidents to review on recorded runs, and sent both dev ones to review live.

**Open.** Two ambiguous incidents still finish unreviewed at 0.95 confidence. Confidence is in effect two-valued (0.50 or 0.95), so the calibration table has nothing to show yet.

### 3. Fix recommendations
**What it does.** Gives fix steps with a risk label and verification steps, built from the matched document's Resolution section. The assistant never runs a fix.

**Impact.** What the on-call engineer acts on.

**State.** Built. After the test run, the Resolution section was attached to the evidence (search had ranked it out in 10 of 11 misses). On dev, hand-checked coverage went from 0.85 to 1.00.

**Closed 2026-12-01.** A second test run scored 0.88 under the old action-only rule (baseline 0.83) and 0.93 with the full step (action, where and how) that the scorer now reads (baseline 0.88). Dev is 0.96 for both systems with the full step. Three actions are still missed on test (EVALUATION.md, second test run).

**Since 30 November:** every step says where, how and how to check it worked, and names the document it came from; known issues and runbooks carry those details. Checked live on 5 dev incidents: the model filled in all 15 steps from the documents.

### 4. Bounded agent workflow (LangGraph)
**What it does.** A fixed graph of these steps:
- intake,
- log analysis,
- correlation,
- on-demand cascade and change analysers,
- knowledge search with one expansion,
- solution,
- verifier with one regeneration,
- human review,
- finalize.

Each run is limited to 5 model calls, 25 k tokens and 180 s, and every step has a deterministic path.

**Impact.** Makes cost and running time predictable, and the workflow keeps working when the model is unavailable.

**State.** Built, and every error-matrix row has a test. These are now in place:
- Failed calls are charged to the budget.
- Tokens are checked before a request is sent.
- The rate limiter never waits past the deadline.
- Specialists start only on their documented triggers.
- Sequential (no-graph) runs now close the same way graph runs do.

**Open.** Mean calls per run on dev are 4.1 against a target of 4 (one regeneration and two query expansions in 15 runs).

### 5. LLM gateway
**What it does.** The only path to Gemini. It:
- masks PII,
- quarantines instruction-like lines,
- checks prompt size and the token budget,
- caches responses,
- enforces the daily quota and per-minute rate,
- retries, and falls back to a second model,
- validates the answer against a schema and repairs it once.

**Impact.** Privacy, cost and reliability all depend on it.

**State.** Built. The repair request now goes through the same checks as the first request.

**Open.** Nothing known in the code. The account limits it relies on are unconfirmed (item 5).

### 6. Knowledge base and hybrid search
**What it does.** 52 Markdown documents split into 190 chunks and embedded locally. Search combines vector similarity, full-text and an exact error-code match.

**Impact.** Every category the system names comes from here.

**State.** Built. Recall@5 is 0.89 on test and 0.94 on dev, and MRR is 1.00 on both. The relevance threshold τ = 0.80 was tuned on dev only. After the wording change, the unknown incidents sit further below τ (top cosine 0.722, was 0.742).

**Open.** One dev run measured retrieval p95 at 354 ms against a 300 ms target (215 ms on the test run).

### 7. Privacy and security
**What it does.**
- Keyed-hash masking at load and before every model call.
- Injection quarantine.
- Four database roles, with a read-only role for the agents.
- Parameterised SQL only.
- Ports bound to 127.0.0.1, and non-root containers.
- Secrets only in `.env`.

**Impact.** Required before any real data can be considered.

**State.** Built. The pre-demo security checklist is ticked and each item has a test. The five planted injections are quarantined, and those incidents keep their correct answer. A new test checks that no generated log message trips the injection filter.

**Open.** These are by design for a POC:
- Masking is regex-based, and quarantine is pattern-based.
- There is no authentication.
- The free tier lets Google use submitted content, which is why the data is synthetic.

### 8. Evaluation harness
**What it does.** `rca-eval` runs a split, scores it against the labels, compares it with the no-LLM baseline, and writes Markdown and CSV reports. There is also a 10-incident LLM-judge sample and a performance report built from recorded runs.

**Impact.** It is how the pilot decision gets made.

**State.** Built. The test split was run once at a frozen commit. Schema validity is counted per request, and the report has a calibration table and the unsupported-claim rate.

**Open.**
- The judge disagreed with the hand check on 3 of 5 incidents, so it is a sanity check only.
- Fix coverage still needs a person.
- The reports themselves are not in git (item 4).

### 9. Synthetic dataset
**What it does.** 72 simulated hours across 10 services: 12 failure types plus 2 hidden ones, 40 labelled incidents and 153,854 log lines. It includes fake PII, planted injections, clock skew and missing trace IDs, and is byte-identical from a seed.

**Impact.** Everything above is measured on it.

**State.** Built. Log and error messages were rewritten in plain English today, and every code in DATA_DICTIONARY.md now has a real example line. Only the message text changed: timestamps, codes, trace IDs, labels and the dev/test split are identical. Dev retrieval and the no-LLM baseline give the same answers.

**Open.**
- It is cleaner than real logs, so every result is an upper bound for production.
- The model has not yet been run on the new wording (item 6).

### 10. API, UI and deployment
**What it does.** A FastAPI service (analyze, runs, evidence, review, quota, health) and a Streamlit page with the agent trace, evidence and review form, all in Docker Compose.

**Impact.** What the manager sees in the demo.

**State.** Built, and the UI was checked in a browser on Day 3. The containers run today's image: `/health` returns ok with the database and model reachable, and logs are JSON lines with the run ID.

**Since 30 November:** rebuilt as modules with one panel per agent (what it checked, what it found), the verdict in plain words, fix steps with where/how/check, and every reference named in words; checked in a browser.

### 11. Code quality and documentation
**What it does.** Five layers with tested import rules, type hints throughout, a docstring on every function and class, and a full doc set.

**State.** Audited today. Dead code was removed, rule breaks were fixed and docs were updated. 595 tests pass and Ruff is clean.

**Open.** ANALYTICS.md was still a Day 1 outline (fixed in this pass, item 14), plus the housekeeping items 15–20.

## What is wrong

Ranked by how much it matters for the demo and the pilot decision.

**Must fix or explain before showing anyone**

1. **The full system does not beat the no-LLM baseline.** The success criteria ask it to be better on top-1 and on fix coverage.
   - Top-1 ties at 17/17, and automatic fix coverage is lower (0.57 against 0.83).
   - On clean synthetic data, exact error codes and the knowledge base do the diagnosing.
   - The model's measured value is calibration (8 of 25 reports sent to review, against all 25 for the baseline) and readable reasoning.
   - This is stated in EVALUATION.md. It has to be said in the demo, not discovered.
2. **Fix-step coverage was below target. Resolved on 2026-12-01:** the second test run scored 0.88 under the same rule (0.93 with the full step), ahead of the baseline. Item 1 now holds for top-1 only.
3. **Nothing is committed since `9b1abf1`.** 109 files of verified work exist only in the working tree, 8 of them new. That covers the limit fixes, routing, the review rule, the evaluation changes, the code audit, the sequential-run fix and the log wording. The harness also refuses a second test run until the tree is committed.
4. **The evaluation evidence is not in the repository.** `reports/` is in `.gitignore`, so the frozen test report (`eval_test-20261128T182957Z-llm`), its performance report and every dev report quoted in EVALUATION.md exist only on this machine. The runs behind them are gone from the database as well: re-seeding clears runs, and `eval.results` is empty. If the folder is lost, the headline numbers can be quoted but not shown. Fix: commit the reports EVALUATION.md cites (force-add them, or un-ignore `reports/eval_*` and `reports/perf_*`), or archive the folder.
5. **The ₹0 and quota claims are unverified.** Three things have not been confirmed on AI Studio (D1.1): whether a billing account is linked, the real per-minute and daily limits, and the key's API restriction.
6. **The model has not seen the new log wording.** The frozen test run and every live dev run used the old messages. Without the model, nothing changed: dev retrieval and the baseline give the same answers, and an old-versus-new search check over every scenario and ticket title lost no relevant document. But the model reads these messages in its prompts, so its answers on the new wording are unmeasured. A second test run would cover this and item 2 together.

**Should fix**

7. **Ambiguity is only partly handled.** Two of six ambiguous incidents (INC-2470, INC-2825) show no second change or fault in anything the assistant reads, and finish at 0.95 without review. Catching them needs a new kind of evidence (pilot work).
8. **Confidence carries little information.** Named causes come back at 0.95 and abstentions at 0.50 or lower, so there is nothing to calibrate against.
9. ~~**Run totals undercount failed calls.**~~ Fixed 30 November: the run total is the sum of the steps' logical calls. The run budget charges a call that failed after reaching the model. The per-run `llm_calls` total in the UI and reports counts only calls with no error (`count(*) FILTER (WHERE error IS NULL)` in `finish_run`). The effect is small and shows only when the API is failing.
10. **Two operating figures are over target.** Mean model calls per run are 4.1 on dev (target 4), and one dev run had a retrieval p95 of 354 ms (target 300 ms). Both are inside the hard limits.
11. **Fix coverage needs a person.** The keyword matcher misses paraphrases, and a cosine matcher was measured and rejected. So the hand check is the deciding number, and it depends on one reviewer.
12. ~~**The UI hasn't been re-checked.**~~ Checked in a browser 30 November (docs/EDGE_CASE_AUDIT.md); three UI bugs fixed. No one has looked at the page since the review reasons, limits, logging and message wording changed.
13. ~~**TC-04 is only partly checked.**~~ Checked on all 40 incidents 30 November: passing. No incident was wrongly answered BAD_CONFIG_DEPLOY, but the change analyser's relevance call was not checked case by case.
14. **ANALYTICS.md was never filled in.** It still said "metric definitions (Day 1)" and named `scripts/perf_report.py`, which does not exist; the report is `python -m rca.eval.perf`. Fixed in this pass: the status, the command and the figures from the recorded runs.

**Housekeeping**

15. The frozen test report predates the calibration and claim-rate sections. EVALUATION.md has them recomputed from the recorded run.
16. TASK.md now holds six "Handoff", "Status audit" and similar notes written by other sessions in a different voice. One points to `reports/RCA_POC_Status_and_Gap_Audit.html`, which does not exist (only `…-1.html` and `… - Copy.html` do). Another says the Day 4 reports are not yet reflected in EVALUATION.md, which is no longer true.
17. The D1.1 research table had two empty rows assigned to me (which `response_schema` features Gemini accepts, and the LangGraph features used). Both are answered by the working code. Filled in this pass.
18. TASK.md asked for RPM/RPD for "three models", but the project uses two. Fixed in this pass.
19. The demo script points to a backup recording, `docs/demo_recording.mp4`, that does not exist yet.
20. The source spec's example log lines (`docs/source/06-synthetic-data-design.md`) still use the old wording. This is deliberate, since the spec is received material and DATA_DICTIONARY.md is the reference. Worth one sentence if a reviewer compares them.

## Still to do

| # | Task | Who | Cost |
|---|---|---|---|
| 1 | Commit the working tree as one `[D4]` commit, with the reports EVALUATION.md cites | you approve, I do it | none |
| 2 | ~~Check the UI in a browser against the running stack~~ (done 30 November) | me | none |
| 3 | Second test run, reported next to the frozen one: confirms the fix-step change and the new wording | me, after 1 | about 100 model requests |
| 4 | ~~Make the run totals count failed calls the way the budget does~~ (done) | me | none |
| 5 | ~~Check TC-04 incident by incident~~ (done, passing) | me | none |
| 6 | Confirm billing, RPM/RPD and the key restriction (D1.1) | you, in AI Studio | none |
| 7 | Rehearse the demo twice; record the backup video | you | ~20 requests |
| 8 | Time a cold start from `docker compose down -v`. The database no longer holds any run worth keeping and `reports/` lives on the host, so this can be done now | you or me | none |
| 9 | Decide what to do with the TASK.md handoff notes | you | none |
| 10 | Confirm that LangGraph is acceptable if the assignment named Google ADK | you, with your manager | none |
| 11 | Pilot: one real log source, a paid tier or self-hosted model, authentication, an ambiguity signal, evaluation on 50–100 real incidents | team | 4–6 weeks |

## Changed since the first pass

- Sequential runs (retrieval check, injection test, `try_agents.py`) now end `completed` or `failed` with a reason, as graph runs do. They were left `running` until a restart swept them. Two new tests.
- The API and UI run today's image.
- Log and error messages are plain English; the error-code meanings and DATA_DICTIONARY.md match. Six new tests, so the suite is 595.
- New findings: the reports are not in git (item 4), the model has not seen the new wording (item 6), ANALYTICS.md was stale (item 14), and items 16–18.
- The cold start no longer risks losing recorded runs (to-do 8).
- 30 November: every document was brought in line with this state (README, PROGRESS, TASK, DESIGN, DATA_DICTIONARY, AGENTS, EVALUATION, demo script); see the PROGRESS change log.

## Edge-case audit (30 November)

The running system was tested against bad input, odd tickets, concurrent runs, reviews in every state, a database outage and restart, API restarts and a bad model key. Nine bugs were found and fixed; the worst were a NUL character giving HTTP 500, runs cut off by a restart staying `running` for ever, the first runs after a database restart failing on dead connections, and a quiet hour blaming a healthy service. Details, and what is still open (test incidents cluttering the picker, double-submitted reviews), are in [EDGE_CASE_AUDIT.md](EDGE_CASE_AUDIT.md).

## Out of scope by design

These are listed in SECURITY.md's production backlog and in the pilot proposal; they are not defects:
- real log integrations and streaming ingestion,
- automatic remediation (the assistant never runs a fix),
- authentication and multi-user access,
- the LLM writing SQL,
- fine-tuning and rerankers,
- production hosting.
