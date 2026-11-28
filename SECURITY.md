# Security

Status: outline (Day 1). Finalised on Day 4, after the security suite runs.

## Data-use statement

This POC uses the **free tier** of the Gemini API. Under the Gemini API Additional Terms, Google may use content submitted on unpaid services to improve its products, and human reviewers may read it. Therefore:

- **Only synthetic data is used.** No real logs, tickets, customer data or internal documents.
- PII-like values in the synthetic data (fake emails, test card numbers, phones, tokens) exist only to prove that masking works.
- The Google Cloud project behind the key has **no billing account** linked, so usage stays on the free tier and costs nothing.
- Running on real data would need a paid tier (where content isn't used for training), or a self-hosted model, plus a data-processing review.

## Assets

Gemini API key · database credentials · pseudonym secret · the synthetic dataset (stands in for production logs) · evaluation ground truth (its integrity is what makes the reported accuracy trustworthy).

## Trust boundaries

| Boundary | Threat | Controls |
|---|---|---|
| Browser → API | malformed or malicious input, oversized bodies | Pydantic `extra="forbid"`, patterns and enums on IDs, 64 KB limit, ports on 127.0.0.1 |
| Logs / KB / incident text → prompt | indirect prompt injection | `<untrusted_*>` tags, quarantine of instruction-like lines, schema-validated output, citation check, no write tools |
| API → Gemini | sensitive data leaving the machine | masking at ingestion and in the gateway, bounded digests, synthetic data |
| API → Postgres | SQL injection, privilege misuse | parameterised SQL only, the LLM never writes SQL, four roles, read-only tool role, timeouts |
| Model output → UI | content rendered as active Markdown/HTML | untrusted text shown as plain text |

## Threats mapped to OWASP Top 10 for LLM Applications

Mapped by name first. The IDs follow the 2025 edition and get checked against the current edition before this file is finalised.

| Threat | Mitigations | Tests |
|---|---|---|
| Prompt injection (LLM01) | quarantine, untrusted tags, read-only allow-listed tools, verifier, human review | TC-17, TC-18, injected dataset incidents |
| Sensitive information disclosure (LLM02) | keyed-hash masking twice, synthetic data, no payload logging outside tests | TC-19, masking audit |
| Improper output handling (LLM05) | flat schemas + Pydantic validation, citation check, plain-text rendering | TC-14, TC-16, UI rendering test |
| Excessive agency (LLM06) | read-only tools, per-agent allow-list, ≤ 3 tool calls, no remediation | TC-11, TC-12 |
| Vector and embedding weaknesses (LLM08) | KB written only by the seed job as `rca_owner`; content hashes; agents read-only | role tests |
| Misinformation (LLM09) | citations checked in code, evidence-based confidence caps, abstention, mandatory review triggers, calibration table | TC-05, TC-16, eval |
| Unbounded consumption (LLM10) | per-run budgets, run deadline, token bucket, daily stop at 90 % of quota | TC-15, TC-23 |

## Database roles

See [ARCHITECTURE.md §7](ARCHITECTURE.md#7-data). The grant matrix is checked by `tests/integration/test_db_roles.py` and `tests/security/test_roles.py`.

## Masking rules

See [DESIGN.md §9](DESIGN.md#9-masking). One `PSEUDONYM_SECRET` keys both ingestion and gateway masking, so placeholders are stable everywhere. Changing the secret changes all of them.

## Pre-demo checklist

- [ ] `git log -p | Select-String AIza` returns nothing; `.env` is ignored by git and Docker.
- [ ] `docker compose ps` shows ports bound to 127.0.0.1 only.
- [ ] As `rca_agent_ro`: INSERT, UPDATE, DELETE and `SELECT` on `eval.*` fail; reading `dataset_tag` fails.
- [ ] As `rca_app`: `SELECT * FROM eval.ground_truth` fails.
- [ ] Injection lines are quarantined, and the injected incidents keep their correct category.
- [ ] Masking audit: zero raw emails, cards, phones, IPs or tokens in recorded LLM payloads.
- [ ] Allow-list: a tool outside an agent's list is refused and logged with `allowed = false`.
- [ ] API fuzz: oversized body, bad incident ID, unknown field → 422; quotes and semicolons in free text are accepted and stored as given; never 500.
- [ ] `docker compose exec api id -u` is not 0.
- [ ] This file states the free-tier data-use terms and "synthetic data only".

## Production backlog

Secret manager and key rotation · paid tier or self-hosted model with a data-processing agreement · Presidio or a DLP API for PII detection · authentication, RBAC, SSO · row-level security per team · audit-log shipping · injection classifier and red-team suite · network policies and mTLS · CI with static analysis (Bandit, Semgrep) · DPDP Act compliance review · retention automation (the POC has a manual purge script).
