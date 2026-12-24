# Security

Status: kept up to date with each change; last updated 2026-12-24. Every item in the pre-demo checklist was checked on 2026-11-29 and is backed by a test that runs with `uv run pytest -q` (and inside Docker with `docker compose --profile test run --rm test`).

## Data-use statement

This POC uses the **free tier** of the Gemini API. Under the Gemini API Additional Terms, Google may use content submitted on unpaid services to improve its products, and human reviewers may read it. Therefore:

- **Only synthetic data is sent to Gemini or Groq**, and the demo holds nothing else. No real logs, tickets, customer data or internal documents.
- Real data for a trial (since 2026-12-19) is allowed only in the separate copy that `config/real.env` starts: its own database, masked on import, Gemini off. It needs your organisation's permission, including how long the data may be kept. Nobody should paste unmasked lines into an AI assistant or a ticket.
- Groq is an optional second provider, off unless `LLM_MODEL_BACKUP` and `GROQ_API_KEY` are set in `.env`. When it is on, it gets the same masked prompts, only for questions Gemini could not answer. It is another company: read its data terms before switching it on, and get separate permission for anything but synthetic data. `config/real.env` keeps it off.
- Tavily searches the web when the cause is unknown or undocumented, only if `TAVILY_API_KEY` is set. Its terms (read 2026-12-24) let it and its AI providers keep the search words and train on them, with no opt-out stated, and pass them to search companies. So it is for made-up data only, and `config/real.env` keeps it off. Permission for Gemini does not cover it.
- PII-like values in the synthetic data (fake emails, test card numbers, phones, tokens) exist only to prove that masking works.
- The Google Cloud project behind the key has **no billing account** linked, so usage stays on the free tier and costs nothing. *(Owner to confirm on AI Studio; see TASK.md D1.1.)*
- Sending real data to a model would need a paid tier (where content isn't used for training), or a self-hosted model, plus a data-processing review.

## Assets

Gemini, Groq and Tavily API keys · database credentials · pseudonym secret · the synthetic dataset (stands in for production logs) · evaluation ground truth (the reported accuracy can be trusted only if this is intact).

## Trust boundaries

| Boundary | Threat | Controls |
|---|---|---|
| Person → UI and API | someone reading or changing incidents that are not theirs, guessed or stolen passwords, a stolen session, a form sent from another site | every API address except `/health`, `/register` and `/sign-in` needs a session; each incident and run is checked against the caller on the server; scrypt hashes with a salt; only a SHA-256 of the session token is stored; `HttpOnly`, `SameSite=Lax` cookie; 12-hour sessions that end at once when an account is switched off; sign-ins limited per username and in total; the forms check `Origin`; every change of a role or of access is recorded with who made it, in a table the app cannot rewrite |
| Browser → API | malformed or malicious input, oversized bodies, a web page reaching the local API through DNS rebinding | Pydantic `extra="forbid"`, patterns and enums on IDs, 64 KB limit (4 MB for adding logs; it is read before the sign-in check, so set a lower limit for unknown callers at the proxy before the app is on a network), ports on 127.0.0.1, `Host` must be `127.0.0.1`, `localhost` or `api` |
| Logs / KB / incident text → prompt | indirect prompt injection | `<untrusted_*>` tags, quarantine of instruction-like lines, schema-validated output, citation check, no write tools |
| API → Gemini, or Groq if switched on | sensitive data leaving the machine | masking at ingestion and in the gateway, bounded digests, synthetic data |
| API → Tavily | private words leaving in a search | masking, then internal codes, system and host names, addresses, paths and IDs removed; 300 characters at most; the words are shown on the page. A person's name typed into a ticket can still get through |
| Web page → prompt and UI | hidden instructions, harmful advice, unsafe links | quarantine and `<untrusted_*>` tags; steps without a returned page dropped; never evidence; labelled as not confirmed with a risk level; plain text; only `https` links; a person decides |
| API → Postgres | SQL injection, privilege misuse | parameterised SQL only, the LLM never writes SQL, four roles, read-only tool role, timeouts |
| Model output → UI | content rendered as active Markdown/HTML | untrusted text shown as plain text |

## Threats mapped to the OWASP Top 10 for LLM Applications

Mapped by name, with the IDs of both editions. Checked on 2026-11-29 against the official lists at genai.owasp.org: the [2025 list](https://genai.owasp.org/llm-top-10/) and the [2026 list](https://genai.owasp.org/top-10-for-llm-applications-2026/), which renumbers several entries and adds Hidden Context Exposure.

| Threat | 2026 | 2025 | Mitigations | Tests |
|---|---|---|---|---|
| Prompt injection | LLM01 | LLM01 | quarantine of instruction-like lines, `<untrusted_*>` tags, a rule in every system prompt, read-only allow-listed tools, verifier, human review | `security/test_injection.py` (TC-17, TC-18), `unit/test_gateway.py` |
| Sensitive information disclosure | LLM02 | LLM02 | keyed-hash masking at ingestion and before every call, synthetic data, payloads recorded only in tests | `security/test_injection.py` (TC-19 audit), `unit/test_masking.py` |
| Excessive agency | LLM03 | LLM06 | read-only tools, per-agent allow-list, ≤ 3 tool calls a turn, the assistant never runs a fix | `unit/test_tools_and_rag.py` (TC-11, TC-12), `unit/test_error_matrix.py` |
| Supply chain | LLM04 | LLM03 | `uv.lock` with `--locked` builds, images named by digest and GitHub actions by commit, updated by hand once a month (README section 10), embedding model baked into the image (no runtime download), no new dependency without review (RULES 25) | Docker build fails on lockfile drift; `tests/unit/test_pinned_images.py` |
| Data and model poisoning | LLM05 | LLM04 | the KB is written only as `rca_owner`, by the seed job, by `rca-import --kb` and by `rca-kb-learn`, which publishes only drafts a person approved, written from a fixed incident, a web solution or the Knowledge base page; the API role can save and decide drafts but cannot rewrite their text or write to `kb`; draft text is masked, joined onto one line so it cannot open document sections, and treated as untrusted like any KB chunk; a lead can withdraw a published fix, which searches then leave out; evaluation searches leave learned documents out; agents read the KB through a read-only role; content hashes on documents; no fine-tuning | `integration/test_db_roles.py`, `integration/test_learned_fixes_db.py`, `unit/test_learned_docs.py` |
| Unbounded consumption | LLM06 | LLM10 | ≤ 5 calls and 18 k tokens per run, 180 s deadline, token bucket at 80 % of RPM, daily stop at 90 % of RPD, a pause after 5 failures in a row, a switch that turns the model off (`LLM_ENABLED`), 64 KB request limit, 4 MB for adding logs (at most 10,000 lines) | `unit/test_gateway.py` (TC-15), `integration/test_graph_e2e.py` (TC-23) |
| Misinformation | LLM07 | LLM09 | citations checked in code, a category must be grounded in a retrieved document, evidence-based confidence caps, abstention, review triggers | `unit/test_error_matrix.py` (TC-16), the evaluation |
| Hidden context exposure | LLM08 | (LLM07, system prompt leakage) | system prompts and context hold no secrets, keys or credentials; the key lives only in the API container's environment; prompts are versioned in the repo and safe to read | `security/test_secrets.py` |
| Vector and embedding weaknesses | LLM09 | LLM08 | local embeddings, KB written only as `rca_owner` (seed job, runbook import, `rca-kb-learn`), retrieval through fixed parameterised SQL, retrieved text treated as untrusted | `integration/test_retriever_db.py`, `integration/test_db_roles.py` |
| Improper output handling | LLM10 | LLM05 | flat response schemas plus Pydantic validation and one repair, invalid citations stripped, untrusted text rendered as plain text | `unit/test_gateway.py` (TC-14), `unit/test_error_matrix.py` |

## Database roles

See [ARCHITECTURE.md §7](ARCHITECTURE.md#7-data). The grant matrix is checked by `tests/integration/test_db_roles.py`: `rca_app` and `rca_agent_ro` cannot read `eval`, `rca_agent_ro` is read-only with a 5 s statement timeout and cannot see `dataset_tag`, `rca_app` can add log lines but not change them, can delete only sign-in sessions and the checkpoint tables it owns, and the other two roles nothing. Reviews and the records of model and tool calls are append-only for `rca_app` (migration 0005).

## Masking rules

See [DESIGN.md §9](DESIGN.md#9-masking). One `PSEUDONYM_SECRET` keys both ingestion and gateway masking, so placeholders are stable everywhere. Changing the secret changes all of them. The API and the import refuse the example secret of `.env.example`, because anyone who knows it can test guesses against a placeholder.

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
- [x] This file states the free-tier data-use terms and that only synthetic data goes to the model.

## Known limits

- Quarantine is pattern-based. `system:` and `assistant:` are hidden at the start of a line or after a quotation mark; elsewhere, and for `developer:`, only when an instruction word such as "you" or "ignore" follows, so that "Operating system: Windows" stays readable. A real log line that starts with `system:` is still hidden, and a fake chat turn in mid-line without such a word is not. Count the hidden lines on a masked sample of real logs before a pilot. It reads a copy of the text without invisible characters and with look-alike wide letters unified, finds phrases split over lines, and knows the basic "ignore previous instructions" in Spanish, French, German and Hindi. Other wordings and languages, letters borrowed from another alphabet, and an instruction split across separate log entries still pass. An injection that avoids the patterns reaches the prompt as tagged, untrusted data; the remaining defences are the system-prompt rule, schema-bound output, read-only tools, the verifier's grounding rule and human review.
- Masking is regex-based (no NER), tuned on the synthetic data's formats. Since 2026-12-01 it also catches AWS and GitHub keys, `sk-proj-` keys, credentials in connection URLs, values after `password=`-style keys and `::` IPv6 addresses. Since 2026-12-19 it also catches US phone numbers, Slack-style tokens, private keys, passwords with no digit after `password:`, public IPv4 addresses that do not look like versions, and values whose field name says what they are (`source_ip`, `db_password`). Since 2026-12-21 it also catches key names with a prefix or suffix (`DB_PASSWORD`), quoted secrets with spaces, `Authorization` headers, cookies, signed links, and GitLab, Stripe-style and newer GitHub keys (DESIGN.md §9). Names, street addresses, employee IDs and formats of your own organisation still pass. So do secrets written as plain prose (`password is ...`), short command options (`mysql -p...`, `curl -u user:...`) and the part of an unquoted password after a space, comma or semicolon. A number written like a US phone number is masked even if it is not one, and a masked destination address cannot be read back from a report.
- Imported files (`rca-import`) are masked before they are stored, and its messages never quote a row. The files themselves stay unmasked in `imports/`: delete them when you no longer need them. The masking has not been checked on real exports yet.
- Engineers can paste log text into an incident or upload a CSV, JSON or text file (since 2026-12-24). A file is read as text and not kept; pictures are not accepted, because the app cannot hide personal data in them. It is masked before it is stored or shown back, read only by analyses of that incident, and only people who can open the incident can add, see or remove it. The page says to use made-up logs, but nothing can check that: in the demo, text someone pastes is masked and then sent to Gemini. Real logs belong in the separate copy, with Gemini off. Removing a paste only leaves it out of later analyses; `rca-purge --imported-days` deletes it.
- For pasted logs `rca_app` may add log lines (seven columns), so someone who takes over the API's database account could add false ones. It cannot change or delete a line.
- Old data is deleted only when someone runs `rca-purge --apply` as `rca_owner`; nothing schedules it. It does not reach backups, export files, tickets typed in by hand or published learned fixes, so these can hold masked real data past the limit.
- Rows loaded before a masking change keep their old masking until the next reload; text sent to the model always gets the current one.
- Sign-in works over plain HTTP, because the app listens only on 127.0.0.1. Put it behind HTTPS before other computers can reach it, or passwords and session cookies can be read on the network. The cookie is marked `Secure` only when the page itself is served over HTTPS.
- Anyone who can open the page can register, and sees nothing until they add an incident or someone assigns them one, except the usernames of the accounts in use: since 2026-12-24 members may assign the incidents they see, so the list of names is open to them. There is no check of who they are, no email step and no second factor.
- People change their own password with the current one, which ends their other sign-ins. For this `rca_app` may write password hashes (migration 0012), so someone who takes over the API's database account could set anyone's password; it could already add sign-ins for them.
- A refused sign-in is logged with the username if that account exists, and as "an unknown account" otherwise, since the name may be a password typed into the wrong field. Nothing sends an alert about repeated refusals yet.
- One person can start at most `RUNS_PER_USER_PER_DAY` *(20)* analyses a day while the model is on. This keeps one account from using up the shared model allowance, but several accounts together still can.
- The sign-in limit is per username, so someone can block a known account for a minute at a time by guessing wrong passwords. Everyone together has 60 sign-ins and registrations a minute. Attempts past the limit of one name do not count towards it, but someone who tries many different names can still use it up, and then nobody can sign in until the attempts stop. Before other computers can reach the app, add a limit per client address at the proxy. Both limits sit in the API process, like the limits below.
- No page can be shown inside another site's frame. Only the sign-in pages also have a policy on scripts: Streamlit needs its own, so on the main page untrusted text is kept harmless by showing it as plain text.
- Who may see an incident is decided in the API, not by PostgreSQL row-level security. Error messages for adding an incident still tell a member that a number is already in use.
- Log lines and similar past problems in a report come from the whole estate: a member sees those cited for their own incident.
- Abuse limits are in-process: `RUN_QUEUE_MAX` *(5)* runs queued or running, and `API_POST_PER_MIN` *(10)* POSTs a minute per signed-in user (429 past either). Both refusals are logged as warnings, as are 40 % of the daily quota, the daily stop, and a pause starting or ending; there is no alert channel, so someone has to read the log. They hold for one API process; several processes would need a shared counter.

## Production backlog

Secret manager and key rotation · paid tier or self-hosted model with a data-processing agreement · Presidio or a DLP API for PII detection · SSO and a second factor · row-level security per team · audit-log shipping · injection classifier and red-team suite (including the OWASP Agentic Top 10 2026) · network policies and mTLS · static analysis in CI (Bandit, Semgrep) · DPDP Act compliance review · scheduled retention (today `rca-purge` is run by hand).
