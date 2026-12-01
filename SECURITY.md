# Security

Status: final for the POC (Day 4). Every item in the pre-demo checklist was checked on 2026-11-29 and is backed by a test that runs with `uv run pytest -q` (and inside Docker with `docker compose --profile test run --rm test`).

## Data-use statement

This POC uses the **free tier** of the Gemini API. Under the Gemini API Additional Terms, Google may use content submitted on unpaid services to improve its products, and human reviewers may read it. Therefore:

- **Only synthetic data is used.** No real logs, tickets, customer data or internal documents.
- PII-like values in the synthetic data (fake emails, test card numbers, phones, tokens) exist only to prove that masking works.
- The Google Cloud project behind the key has **no billing account** linked, so usage stays on the free tier and costs nothing. *(Owner to confirm on AI Studio; see TASK.md D1.1.)*
- Running on real data would need a paid tier (where content isn't used for training), or a self-hosted model, plus a data-processing review.

## Assets

Gemini API key · database credentials · pseudonym secret · the synthetic dataset (stands in for production logs) · evaluation ground truth (its integrity is what makes the reported accuracy trustworthy).

## Trust boundaries

| Boundary | Threat | Controls |
|---|---|---|
| Browser → API | malformed or malicious input, oversized bodies, a web page reaching the local API through DNS rebinding | Pydantic `extra="forbid"`, patterns and enums on IDs, 64 KB limit, ports on 127.0.0.1, `Host` must be `127.0.0.1`, `localhost` or `api` |
| Logs / KB / incident text → prompt | indirect prompt injection | `<untrusted_*>` tags, quarantine of instruction-like lines, schema-validated output, citation check, no write tools |
| API → Gemini | sensitive data leaving the machine | masking at ingestion and in the gateway, bounded digests, synthetic data |
| API → Postgres | SQL injection, privilege misuse | parameterised SQL only, the LLM never writes SQL, four roles, read-only tool role, timeouts |
| Model output → UI | content rendered as active Markdown/HTML | untrusted text shown as plain text |

## Threats mapped to the OWASP Top 10 for LLM Applications

Mapped by name, with the IDs of both editions. Checked on 2026-11-29 against the official lists at genai.owasp.org: the [2025 list](https://genai.owasp.org/llm-top-10/) and the [2026 list](https://genai.owasp.org/top-10-for-llm-applications-2026/), which renumbers several entries and adds Hidden Context Exposure.

| Threat | 2026 | 2025 | Mitigations | Tests |
|---|---|---|---|---|
| Prompt injection | LLM01 | LLM01 | quarantine of instruction-like lines, `<untrusted_*>` tags, a rule in every system prompt, read-only allow-listed tools, verifier, human review | `security/test_injection.py` (TC-17, TC-18), `unit/test_gateway.py` |
| Sensitive information disclosure | LLM02 | LLM02 | keyed-hash masking at ingestion and before every call, synthetic data, payloads recorded only in tests | `security/test_injection.py` (TC-19 audit), `unit/test_masking.py` |
| Excessive agency | LLM03 | LLM06 | read-only tools, per-agent allow-list, ≤ 3 tool calls a turn, the assistant never runs a fix | `unit/test_tools_and_rag.py` (TC-11, TC-12), `unit/test_error_matrix.py` |
| Supply chain | LLM04 | LLM03 | `uv.lock` with `--locked` builds, pinned base and database image tags, embedding model baked into the image (no runtime download), no new dependency without review (RULES 25) | Docker build fails on lockfile drift |
| Data and model poisoning | LLM05 | LLM04 | the KB is written only by the seed job as `rca_owner`; agents read it through a read-only role; content hashes on documents; no fine-tuning | `integration/test_db_roles.py` |
| Unbounded consumption | LLM06 | LLM10 | ≤ 5 calls and 25 k tokens per run, 180 s deadline, token bucket at 80 % of RPM, daily stop at 90 % of RPD, 64 KB request limit | `unit/test_gateway.py` (TC-15), `integration/test_graph_e2e.py` (TC-23) |
| Misinformation | LLM07 | LLM09 | citations checked in code, a category must be grounded in a retrieved document, evidence-based confidence caps, abstention, review triggers | `unit/test_error_matrix.py` (TC-16), the evaluation |
| Hidden context exposure | LLM08 | (LLM07, system prompt leakage) | system prompts and context hold no secrets, keys or credentials; the key lives only in the API container's environment; prompts are versioned in the repo and safe to read | `security/test_secrets.py` |
| Vector and embedding weaknesses | LLM09 | LLM08 | local embeddings, KB written only by the seed job, retrieval through fixed parameterised SQL, retrieved text treated as untrusted | `integration/test_retriever_db.py`, `integration/test_db_roles.py` |
| Improper output handling | LLM10 | LLM05 | flat response schemas plus Pydantic validation and one repair, invalid citations stripped, untrusted text rendered as plain text | `unit/test_gateway.py` (TC-14), `unit/test_error_matrix.py` |

## Database roles

See [ARCHITECTURE.md §7](ARCHITECTURE.md#7-data). The grant matrix is checked by `tests/integration/test_db_roles.py`: `rca_app` and `rca_agent_ro` cannot read `eval`, `rca_agent_ro` is read-only with a 5 s statement timeout and cannot see `dataset_tag`, nobody but the owner can delete.

## Masking rules

See [DESIGN.md §9](DESIGN.md#9-masking). One `PSEUDONYM_SECRET` keys both ingestion and gateway masking, so placeholders are stable everywhere. Changing the secret changes all of them.

## Pre-demo checklist

Checked on 2026-11-29.

- [x] No Google API key anywhere in git history (`git log -p --all`, full key pattern: 0 matches); `.env` is untracked and listed in `.gitignore` and `.dockerignore` (`security/test_secrets.py`).
- [x] `docker compose ps` shows db, api and ui bound to 127.0.0.1 only.
- [x] As `rca_agent_ro`: INSERT, UPDATE, DELETE and `SELECT` on `eval.*` fail; reading `dataset_tag` fails (`integration/test_db_roles.py`).
- [x] As `rca_app`: `SELECT * FROM eval.ground_truth` fails (TC-21).
- [x] The five planted injection lines are quarantined, and those incidents keep their correct category (`security/test_injection.py`).
- [x] Masking audit: zero raw emails, cards, phones, JWTs or bearer tokens in the recorded prompts of those five incidents (`security/test_injection.py`).
- [x] Allow-list: a tool outside an agent's list is refused and logged with `allowed = false` (TC-11).
- [x] API fuzz: oversized body → 413; bad incident ID, unknown field, bad enum or date → 422; quotes and semicolons in free text accepted and stored as given; 200 random bodies, never a 500 (`security/test_api_fuzz.py`).
- [x] `docker compose exec api id -u` returns 10001; the ui container holds no secrets.
- [x] This file states the free-tier data-use terms and "synthetic data only".

## Known limits

- Quarantine is pattern-based. A paraphrased injection that avoids the patterns reaches the prompt as tagged, untrusted data; the remaining defences are the system-prompt rule, schema-bound output, read-only tools, the verifier's grounding rule and human review.
- Masking is regex-based (no NER), tuned on the synthetic data's formats. Since 2026-12-01 it also catches AWS and GitHub keys, `sk-proj-` keys, credentials in connection URLs, values after `password=`-style keys and `::` IPv6 addresses. Names, street addresses and free-form secrets (a password after "key:" with no digit in it) still pass.
- There is no authentication: the API and UI are for one person on localhost.

## Production backlog

Secret manager and key rotation · paid tier or self-hosted model with a data-processing agreement · Presidio or a DLP API for PII detection · authentication, RBAC, SSO · row-level security per team · audit-log shipping · injection classifier and red-team suite (including the OWASP Agentic Top 10 2026) · network policies and mTLS · CI with static analysis (Bandit, Semgrep) and dependency scanning · DPDP Act compliance review · retention automation.
