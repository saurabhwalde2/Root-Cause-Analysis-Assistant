# RCA Assistant POC: one-page summary

**What it is.** A local assistant that takes an incident ticket, reads the logs around it, works out which service failed first, finds the matching known issue, postmortem or runbook, and proposes a root cause with cited evidence, a confidence score and fix steps. An engineer approves or corrects every answer; the assistant never runs a fix.

**What was built in four days.** A bounded LangGraph workflow of specialised agents (log analysis, error correlation, on-demand cascade and change analysers, hybrid knowledge search, solution, verifier, human review), a FastAPI service, a Streamlit UI, and a PostgreSQL + pgvector store, all in Docker Compose. A deterministic synthetic dataset stands in for production: 154 k log lines over 72 h across 10 services, 40 labelled incidents, 52 knowledge-base documents. The automated tests include a security suite.

## Results (test split: 25 incidents, run once with a frozen configuration)

| | Result | Target |
|---|---|---|
| Right root-cause category (known, noisy, cascading) | **17/17** (95 % CI 82 to 100 %) | ≥ 70 % |
| Right category among top 3 (all but unknown) | **21/21** (85 to 100 %) | ≥ 85 % |
| Right origin service (all 25) | **25/25** (87 to 100 %) | ≥ 80 % (cascading) |
| Unknown incidents answered "UNKNOWN" and sent to review | **4/4** (51 to 100 %) | ≥ 60 % |
| Citations that point at real retrieved evidence | **100 %** | 100 % |
| Fix steps covering the expected actions | 0.57 automatic, **0.74** after a hand check; **0.88** in the second test run (2026-12-01, same rule; baseline 0.83) | ≥ 0.70 |
| Time per analysis, p50 / p95 (excluding rate-limit waits) | **6.7 s / 36.5 s** | ≤ 25 s / ≤ 60 s |
| Model calls per analysis, mean / max | 3.9 / 5 | ≤ 4 / ≤ 5 |

A model-judged sample of 10 scored 4.4/5 for correctness and 4.8/5 for staying within the evidence; a hand check of five agreed on the average but not case by case, so treat it as a sanity check.

Since then the assistant was measured on harder synthetic data, a simulated internal IT estate (52 incidents, 2026-12-24). It named the right cause in 43 of the 44 incidents that have one, against 37 for the baseline without a model, and left all 8 unknown causes as UNKNOWN.

The data is synthetic and cleaner than real logs, n = 25, and one model was tested, so these numbers are an upper bound. A deterministic baseline with no model at all also gets every category right on this data: on clean logs, exact error codes plus the knowledge base do most of the work. What the model adds is calibrated confidence (it sent 8 of 25 reports to review against 25 of 25 for the baseline), readable reasoning, and alternatives. Its weak spot was fix steps: the baseline covered more expected actions (0.83) because it copies the matched document's resolution. The cause was found (search rarely returned the Resolution section) and fixed after the test run: on the dev split, hand-checked fix coverage went from 0.85 to 1.00 with accuracy unchanged. A second test run on 2026-12-01 confirmed it: the model's fix coverage rose from 0.57 to 0.88 under the same rule, ahead of the baseline's 0.83, with category and origin still 17/17 and 25/25 (0.93 against 0.88 when each step's where and how are scored too). This is the test split's second use, so treat it as a confirmation rather than a fresh held-out result.

## Cost

₹0. It uses the Gemini free tier on a project without billing, and the embeddings and the database run locally. A full analysis uses about 4 model requests and 6 500 tokens; the free daily quota allows roughly 100 analyses.

## Risks

- Real data: the free tier lets Google use submitted content; real logs need a paid tier or a self-hosted model, plus a data-processing review.
- Messier logs: real logs have inconsistent error codes and missing traces; accuracy will be lower than here.
- Over-trust: all four ambiguous test incidents were answered correctly but at 0.95 confidence and without review; a review rule added afterwards (a second change or a second fault in the logs) now sends 4 of the 6 ambiguous incidents to review on the recorded runs, but two show no second signal at all. Telling when two causes are plausible is the first thing to strengthen in a pilot.
- Access: people sign in, members see only their own incidents and leads see all. It still runs on one computer only; it needs HTTPS before a team can share it.

## Proposal: a 4 to 6 week pilot

1. One real log source and one team's past incidents (read-only access).
2. A paid-tier or self-hosted model under a data-processing agreement.
3. Evaluate on 50 to 100 real past incidents with the same harness, against the same targets.
4. Company single sign-on and per-team access; secrets in a secret manager.

Decision needed: whether to run the pilot, with which team, and which model hosting option.
