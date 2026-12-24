# Requirements

## Problem

Most of an incident's downtime goes on finding the cause, not fixing it. Engineers grep logs across services, misread cascades (the gateway shouts loudest but is rarely at fault), and depend on whoever remembers the old postmortem. This POC tests whether an assistant can do the first hour of that investigation in about a minute, with evidence an engineer can check.

## Users

| User | Uses it to | Needs |
|---|---|---|
| On-call / SRE | get a probable cause and runbook steps, then approve or correct | speed, evidence links, an honest "I don't know" |
| Application developer | see whether their service is the cause or a victim | per-trace timeline, origin service |
| Support / NOC (L1 and L2) | triage before escalating | plain summary, severity, who to escalate to |
| Engineering manager | decide whether to pilot | accuracy against targets, cost, risks |

## Functional requirements

| ID | Requirement |
|---|---|
| FR-1 | Accept an incident (id, title, symptom, severity, reported_at, optional affected services), from the seeded list or a custom form. |
| FR-2 | Summarise the logs in the incident window: error clusters, first/last seen, spikes, latency changes. |
| FR-3 | Identify the origin service and the failure pattern across services. |
| FR-4 | Retrieve relevant known issues, postmortems and runbooks, and cite them by stable ID. |
| FR-5 | Return the root-cause category, origin, confidence, up to two alternative hypotheses, fix steps with risk labels, verification steps and an escalation target. |
| FR-6 | Run specialist agents only when their triggers fire, and record which ran and why. |
| FR-7 | Abstain (UNKNOWN) when the evidence doesn't support a known category, while still naming the origin. |
| FR-8 | Let a human approve, correct or reject any report; store the decision. |
| FR-9 | Show the agent trace: steps, tools, timings, LLM calls, tokens, warnings. |
| FR-10 | Produce a deterministic report when the LLM is unavailable. |
| FR-11 | Evaluate against labelled incidents and write a report, including a no-LLM baseline. |
| FR-12 | When the cause is unknown or no known problem matches, search the web and suggest a solution with its sources, apart from the report. A person accepts or rejects it. |

## Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | Runs locally with Docker Compose; one command each to start the database, load data and start the app. |
| NFR-2 | p50 ≤ 25 s and p95 ≤ 60 s per analysis (excluding rate-limit waiting); ≤ 5 LLM calls and ≤ 18 k tokens per run, plus one more for the web search, only when it runs; 180 s deadline. |
| NFR-3 | No PII in LLM payloads; only synthetic data goes to the LLM; ₹0 spend. Masked real data is allowed only in the separate copy (`config/real.env`), with the LLM off. |
| NFR-4 | Read-only, allow-listed agent tools; least-privilege database roles; ports bound to 127.0.0.1; non-root containers. |
| NFR-5 | Structured, validated outputs; every run ends completed, awaiting_review or failed with a reason. |
| NFR-6 | Reproducible: the dataset is byte-identical from a seed; evaluation reports record the commit, model and settings. |

## Success criteria (test split, 25 incidents)

| Measure | Target |
|---|---|
| Top-1 category (strict, known + noisy + cascading) | ≥ 70 % |
| Top-3 category | ≥ 85 % |
| Origin accuracy on cascading cases | ≥ 80 % |
| Correct abstention on unknown cases / false abstention on known | ≥ 60 % / ≤ 15 %; every unknown case flagged for review |
| Citation validity | 100 % |
| Recall@5 / MRR | ≥ 0.80 / ≥ 0.60 |
| Fix-action coverage | ≥ 70 % mean |
| Run success | ≥ 95 % |
| Full system vs no-LLM baseline | better on top-1 and fix coverage |
| Security checklist | complete; injected incidents keep their correct label |

Results are reported as counts next to percentages ("19/25"). They're an upper bound on real-world accuracy, because synthetic data is cleaner than production logs. Method: [EVALUATION.md](EVALUATION.md).

## Scope

**In:** synthetic logs for 9 services + 1 external dependency, 12 failure types + 2 hidden unknown scenarios (the online shop), and since 2026-12-17 an internal IT estate with 33 incident types ([docs/IT_DATASET.md](docs/IT_DATASET.md)), 4 core + 3 conditional agents, human review, hybrid RAG, FastAPI, Streamlit, Docker Compose, Postgres + pgvector, masking, injection defences, least-privilege roles, accounts with member and lead roles (added 2026-12-21), pytest suite, evaluation on 40 labelled shop incidents and 52 IT ones.

**Out:** real log or monitoring integrations, streaming ingestion, metrics/traces as inputs, automatic remediation, single sign-on and multi-tenancy, natural-language-to-SQL, fine-tuning, rerankers, Kubernetes, cloud deployment, production SLAs.

## Constraints and assumptions

- Four focused days, one engineer, one laptop (Windows 11, Docker Desktop, ≥ 16 GB RAM).
- Gemini free tier: quotas per project and model, resetting at midnight Pacific (13:30 IST). Content may be used by Google, so only synthetic data is sent to it.
- The Google Cloud project behind the key has no billing account linked.
- Logs arrive as a batch, not a stream.
