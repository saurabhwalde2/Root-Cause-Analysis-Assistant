# Data dictionary

The meaning of every table, column, code and label. The DDL is in [db/init/02_schema.sql](db/init/02_schema.sql), and grants are in [db/init/03_grants.sql](db/init/03_grants.sql). **PII?** says whether a column can hold personal data *before* masking. Everything is masked at ingestion.

## app: observed system

### app.services
| Column | Type | Meaning | Example | PII? | Source |
|---|---|---|---|---|---|
| service_id | text PK | service name | `payment-service` | no | catalog file (`RCA_CATALOG`, default `src/rca/catalogs/demo.toml`) |
| tier | text | `edge`, `core`, `data` or `external` | `core` | no | taxonomy |
| owner_team | text | team to escalate to | `team-payments` | no | taxonomy |
| depends_on | text[] | direct downstream dependencies | `{postgres-payments,ext-payment-provider}` | no | taxonomy |

`ext-payment-provider` is a row with tier `external`. It emits no logs; its failures show up in payment-service. In the IT dataset the external rows are `isp-uplink`, `ext-mail-relay` and `ext-mfa-provider`. `unlisted-system` stands for any system the catalog does not have ("Not listed / other" on the pages; owner "not known"). `rca-migrate` adds every catalog service the table lacks, so logs can be saved for each one a person can choose. Seeding alone loads only the services of the seeded system.

### app.log_events
Migration 0009 added an index on `import_id` here and on `kb.chunks.doc_id`; no column changed.

| Column | Type | Meaning | Example | PII? | Source |
|---|---|---|---|---|---|
| log_id | bigint PK | load order (time order); cited as `log:<id>` | `88123` | no | identity |
| ts | timestamptz | event time, UTC, includes per-host clock skew | `2026-11-02 10:41:07.412+00` | no | generator |
| service_id | text FK | emitting service | `payment-service` | no | generator |
| host | text | emitting host | `payment-7c9f-2` | no | generator |
| level | text | `DEBUG` `INFO` `WARN` `ERROR` `FATAL` | `ERROR` | no | generator |
| error_code | text | code from the catalogue below, or null | `PAY-4012` | no | generator |
| message | text | log text, masked | `Could not get a database connection within 5000 ms: …` | **yes** | generator → masking |
| correlation_id | text | trace ID shared by all spans of a request; ~3 % missing | `c-8f3a1d0c2b7e` | no | generator |
| span_id | text | span ID | `s-91ab02ce` | no | generator |
| http_status | int | response status, if any | `503` | no | generator |
| latency_ms | int | span duration | `5012` | no | generator |
| attrs | jsonb | endpoint, version, and sometimes customer email / phone / client IP / source IP / user_id; masked, also by field name | `{"endpoint":"/v1/charge","version":"2.14.0"}` | **yes** | generator → masking |
| dataset_tag | text | opaque ID of the incident window the line falls in; null outside windows. **Not readable by `rca_app` or `rca_agent_ro`.** | `W-3fa2` | no | generator |
| import_id | bigint FK | the import that loaded the line; null for demo data. Not readable by `rca_app` or `rca_agent_ro` (migration 0006) | `3` | no | `rca-import` |
| source_key | text, unique | keyed hash of the export's event ID, or of the line and its occurrence in the file; stops a second import of it. Not readable by `rca_app` or `rca_agent_ro` (migration 0006) | `9f2c…-1` | no | `rca-import` |
| paste_id | bigint FK | the paste the line came from; null for every other line. The log tools read such a line only for its own incident. `rca_agent_ro` may read it, `rca_app` only set it when adding a line (migration 0014) | `7` | no | the page |

For imported lines, `correlation_id` and `span_id` are keyed hashes of the originals, `host` is masked, and `attrs` holds only `source_code`: the original error code, when it does not fit our form.

For pasted lines, `correlation_id` is a keyed hash too, `message` is masked and starts with `[time assumed]` if the text had no usable time, and `host`, `span_id`, `http_status` and `latency_ms` are empty.

### app.pasted_logs
One row per text an engineer pasted into an incident: `paste_id`, `incident_id` (rows go with it), `text_hash` (keyed; stops the same text being added twice), `lines`, `without_time` (how many of them got the incident's report time), `pasted_by` (username), `pasted_at`, `removed_by`, `removed_at` (set: later analyses leave its lines out). The lines are in `app.log_events` and are deleted with their row. `rca_app` may read and add rows and set the two `removed` columns; `rca_agent_ro` and `rca_eval` cannot read it. Added by migration 0014.

### app.imports
One row per file loaded by `rca-import`: `import_id`, `kind` (`logs`, `changes`, `incidents`), `source` (the mapping's system name), `file_sha256`, `rows_read`, `rows_loaded`, `rows_known` (already stored), `rows_refused`, `imported_at`. Only `rca_owner` writes it and `rca_eval` may read it. While it has rows, `rca-seed` refuses to run. Added by migration 0006.

### app.change_events
| Column | Type | Meaning | Example |
|---|---|---|---|
| change_id | text PK | numbered in time order; cited as `chg:<id>`. An imported change keeps its own `CHG-` number unless another system already used it; then, or with any other ID, it gets a fixed number | `CHG-311` |
| ts | timestamptz | when the change went live | |
| service_id | text FK | changed service | `payment-service` |
| change_type | text | `deploy` `config` `feature_flag` `key_rotation` `migration` | `deploy` |
| version | text | new version for deploys; null otherwise | `2.14.0` |
| details | jsonb | config diff, notes, author; masked. Imported changes add `external_id` and `source` (the mapping's system name) | `{"config_diff":{"DB_POOL_MAX":["50","10"]}}` |

About 70 % of changes are unrelated to any incident.

### app.incidents
| Column | Type | Meaning | PII? |
|---|---|---|---|
| incident_id | text PK | `INC-` + 4 to 6 digits | no |
| title, symptom | text | ticket text as a user would write it, never with category names; masked | **yes** (reporter emails) |
| reported_at | timestamptz | when the ticket was raised (UTC); the analysis window is computed from it | no |
| severity | text | `SEV1`…`SEV4` | no |
| window_start, window_end | timestamptz | set by intake_guard at analysis time | no |
| affected_services | text[] | what the reporter saw failing | no |
| status | text | `open` (default), `in_progress` or `resolved`; set by engineers in the UI, never by the assistant (migration 0002) | no |
| status_version | int | +1 on every status change; a change sent with an older version is refused (409) | no |
| external_ref | text, unique | `system:ticket number` of an imported incident, masked; null otherwise (migration 0006) | no |
| status_changed_at | timestamptz | time of the latest status change; the dashboard's resolved time when `status = 'resolved'` | no |
| created_by | text FK, null | the account that added the incident; null for generated and imported ones (migration 0010) | username |
| assigned_to | text FK, null | the account it is assigned to now; null means nobody (migration 0010) | username |

A member sees an incident when they are its `created_by` or `assigned_to`. A lead sees all of them.

### app.users
One row per account. `rca_app` may add accounts and change `role`, `active` and, since migration 0012, `password_hash` (the API asks for the current password first); `rca-user`, as `rca_owner`, resets a forgotten one. `rca_agent_ro` and `rca_eval` cannot read this table or `app.sessions`. Kept when the data is reseeded. Added by migration 0010.

| Column | Type | Meaning | PII? |
|---|---|---|---|
| username | text PK | 3 to 40 of `a-z 0-9 . _ -` | username |
| password_hash | text | scrypt with a random salt and its cost settings; the password itself is never stored | secret |
| role | text | `member` (default) or `lead` | no |
| active | boolean | false once a lead switches the account off; it then cannot sign in | no |
| created_at | timestamptz | when it was registered | no |

### app.sessions
One row per sign-in, deleted at sign-out, when the account is switched off or its password is reset or changed (the session that changed it stays), and at the first sign-in after it expires. Added by migration 0010.

| Column | Type | Meaning | PII? |
|---|---|---|---|
| token_hash | text PK | SHA-256 of the token in the browser's cookie | no |
| username | text FK | whose sign-in it is | username |
| created_at, expires_at | timestamptz | a sign-in lasts 12 hours | no |

### app.user_changes
One row per real change of a role or of `active`: `username`, `old_role`, `new_role`, `old_active`, `new_active`, `changed_by` (the lead's username, or `rca-user` for the command) and `changed_at`. `rca_app` may read and add rows, not change or delete them; `rca_agent_ro` and `rca_eval` cannot read it. No foreign keys, so the history outlives the account. Kept when the data is reseeded. Nothing shows it in the app: read it as `rca_owner`. Added by migration 0013.

### app.incident_assignments
One row per assignment, written in the same transaction as `incidents.assigned_to`. `rca_app` may read and insert, and fill in `seen_at`; it can change or delete nothing else. Added by migration 0010.

| Column | Type | Meaning | PII? |
|---|---|---|---|
| assignment_id | bigint PK | identity | no |
| incident_id | text FK | the incident (rows go with it) | no |
| assigned_to | text FK, null | the new assignee; null means nobody | username |
| assigned_by | text FK | who did it: a lead, or since 2026-12-24 a member who could see the incident | username |
| assigned_at | timestamptz | when | no |
| seen_at | timestamptz, null | when the assignee first opened the incident; until then the page lists it as new (migration 0011) | no |

### app.incident_status_events
One row per status change, written in the same transaction as the change. `rca_app` may read and insert, never update or delete. Added by migration 0002.

| Column | Type | Meaning | PII? |
|---|---|---|---|
| event_id | bigint PK | identity | no |
| incident_id | text FK | the incident (rows go with it) | no |
| from_status, to_status | text | `open`, `in_progress` or `resolved` | no |
| comment | text ≤ 2,000 | why; masked before it is stored | **masked** |
| verified_check | text ≤ 500 | the check that showed recovery, usually one of the report's verification steps; masked | no |
| changed_by | text ≤ 60 | the username that was signed in. Rows from before 2026-12-21 hold a typed name, `Unnamed user` or `local-user` | username |
| changed_at | timestamptz | when | no |

### app.kb_drafts
A fix saved from an incident marked `resolved`, or a document written on the Knowledge base page, proposed for the knowledge base. Added by migration 0003; documents without an incident since migration 0016. An incident can have one `draft` or `approved` row at a time (unique index, migration 0007). `rca_app` may read and insert, and update only `status`, `decided_by` and `decided_at`, so a decision cannot rewrite the text. Only `rca-kb-learn`, as `rca_owner`, publishes. A lead can turn `published` into `withdrawn` (migration 0013).

| Column | Type | Meaning | PII? |
|---|---|---|---|
| draft_id | bigint PK | identity; the published document is `LRN-` plus this number, four digits (`LRN-0007`). After a re-seed, numbering continues above the highest published `LRN-` document | no |
| incident_id | text FK | the fixed incident (drafts go with it); null for a document written on the Knowledge base page | no |
| title | text ≤ 200 | short title | no |
| category, origin_service | text | optional root-cause category and starting service | no |
| error_codes | text[] | up to 5 codes such as `CFG-4001`; drive the exact-match boost once published | no |
| symptoms, cause | text ≤ 1,000 | what users saw; what caused it; masked | **masked** |
| fix | text ≤ 2,000 | what fixed it; masked | **masked** |
| verification | text ≤ 500 | how recovery was confirmed; masked | **masked** |
| status | text | `draft` (waiting), `approved`, `rejected`, `published` or `withdrawn`; a `draft` can be approved or rejected, an `approved` one still rejected until it is published, and only a `published` one withdrawn | no |
| created_by, decided_by | text ≤ 60 | usernames of the writer and of the lead who decided; not copied into the published document | username |
| created_at, decided_at, published_at | timestamptz | when | no |
| published_doc_id | text | the `kb.documents` ID once published | no |
| replaces_doc_id | text | the document this is a new version of; it is left out of search once this one is published. One waiting or approved draft per document (unique index). Null for a new document | no |
| source_urls | text[] | the web pages a fix came from, shown to the lead; not copied into the published document | no |

An incident has at most one draft waiting or approved at a time (checked by the API).

### app.kb_withdrawals
One row per withdrawn or replaced document: `doc_id` (primary key), `withdrawn_by` (a lead's username, or `rca-kb-learn` for the command) and `withdrawn_at`. Searches leave these documents out. It is separate from the draft because `rca-purge` and a reseed delete the draft with its ticket. `rca_app` may read and add rows; `rca_agent_ro` may read `doc_id` only; `rca_eval` nothing. Kept when the data is reseeded, and its IDs are never given to a new fix. Added by migration 0013.

## app: assistant runs

| Table | Grain | Key columns |
|---|---|---|
| analysis_runs | one run of the graph | `run_mode` (`demo`/`eval`/`test`), `started_by` (username; null for the evaluation and for runs before migration 0013), `status`, `model_name`, `llm_calls` (logical calls, cache hits included), `tokens_in/out/thinking`, `rate_limit_wait_ms`, `latency_ms` (analysis time: written when the run completes or pauses for review, never including the reviewer's time), `used_fallback`, `deterministic`, `error` |
| agent_steps | one node execution | `agent_name`, `status` (`ok`/`fallback`/`skipped`/`error`), `output` (jsonb; `model_switches` in it lists AI models that gave no answer: `from_model`, `to_model`, `reason`), `reason` (why a specialist ran), `llm_calls`, tokens, `duration_ms` |
| tool_calls | one tool call | `tool_name`, `args`, `rows_returned`, `allowed`, `duration_ms`, `error` |
| llm_calls | one request sent to an AI model (cache hits flagged) | `task`, `model`, `attempt`, `cached`, `valid_first_try`, `repaired`, tokens, `latency_ms`, `wait_ms`, `usage_date_pt` (Pacific date: the quota day). `rca_app` may read and insert only (migration 0005). A reload keeps today's uncached rows, without their run, so the daily quota stop still counts them |
| rca_reports | the final report of a run | `root_cause_category`, `origin_service`, `confidence`, `needs_review`, `evidence`, `solution`, `report` (full JSON; each `recommended_fix` step has `order`, `action`, `risk`, and optional `where`, `how`, `check`, `source_ref`) |
| human_reviews | one review | `decision` (`approved`/`corrected`/`rejected`), `corrected_category`, `corrected_origin`, `comments`, `reviewer` (the username that was signed in; older rows hold a typed name, `Unnamed user` or `local-user`; `rca-eval` for harness approvals) |
| review_step_verdicts | one reviewer verdict on one fix step | `review_id` (rows go with the review), `step_order` (1 to 10, the report's step number), `verdict` (`good`/`wrong`/`not_tried`), `note` (≤ 500, masked). Key (`review_id`, `step_order`). Steps the reviewer did not judge have no row. `rca_app` may read and insert only. Added by migration 0003 |
| web_suggestions | the solution suggested from the web for one run (migration 0015) | `run_id` (key; the row goes with its run), `query` (the words sent, empty if none were), `outcome` (`suggested`/`nothing_useful`/`failed`), `cause`, `steps` (jsonb: action, risk, how, check, source), `sources` (jsonb: number, title, url), `problem` (why it failed), `created_at`, `decision` (`accepted`/`rejected`), `reason` (≤ 500, masked), `decided_by`, `decided_at`. `rca_app` may add rows and change only the last four; `rca_eval` and `rca_agent_ro` cannot read it |
| llm_cache | one cached response | `cache_key` (sha256 of model, prompt version, inputs, schema, tools, thinking level), `response`, `hits`; `rca-purge` deletes rows older than 30 days |
| schema_version | one applied schema change | `version` (int, key; 1 is the baseline `db/init/02_schema.sql`), `name` (migration file name), `applied_at`. Created and written only by `rca-migrate` as `rca_owner`; `rca_app` may only read it (migration 0008), to check at startup that the database is not behind the code. Added 2026-12-17 |

## kb

| Table | Column | Meaning |
|---|---|---|
| documents | doc_id | `KI-007`, `PM-2025-031`, `RB-DB-02`, `DOC-003` |
| | doc_type | `known_issue` `postmortem` `runbook` `other`, or `learned` for a fix published from `app.kb_drafts` (IDs `LRN-0001` …). Re-ingesting the curated documents never removes `learned` ones; evaluation searches leave them out |
| | service_ids, error_codes | from front-matter; `error_codes` drives the exact-match boost |
| | category | root-cause category, or null for general documents |
| | content_sha256 | hash of the text, the embedding model and the chunk settings; a document is loaded again when any of them changes |
| chunks | chunk_id | `<doc_id>#c<n>`; cited as `kb:<chunk_id>` |
| | content | chunk text, prefixed with a context header |
| | embedding | `vector(384)`, bge-small-en-v1.5, normalised |
| | embed_model | model that produced the embedding |
| | tsv | generated `to_tsvector('english', content)` |

Known issues and runbooks write their Resolution section as numbered steps, each followed by `Where:`, `How:` and `Check:` lines, for example:

```
1. Restore the previous key to the key set.
   Where: auth-service, the jwt-signing key set.
   How: publish the previous public key again next to the new one; do not remove the new key, so tokens signed with either key verify.
   Check: AUTH-4010 errors stop within five minutes and the gateway's 401 rate falls back to normal.
```

Postmortems keep a one-line "what we did". The steps live in `src/rca/data_gen/kb_resolutions.py`.

## eval (read only by `rca_eval`)

### eval.ground_truth
| Column | Meaning |
|---|---|
| split | `dev` (15, tuning) or `test` (25, reporting) for the shop dataset; `it` (all 52) for the internal IT dataset. Migration `0004_it_split.sql` added `it` to the check. |
| scenario_type | scenario key, e.g. `db_pool_after_config_reset` |
| difficulty | see below |
| root_cause_category | the correct category (`UNKNOWN` for hidden causes) |
| acceptable_categories | also-acceptable answers (ambiguous cases, config-reset pool exhaustion) |
| origin_service | where the fault starts |
| key_fix_actions | short labels the recommended fix should cover |
| relevant_doc_ids | primary KB documents for Recall@5 / MRR |
| hidden_cause | for unknown scenarios only |

### eval.results
One row per (eval run, incident). With `rca-eval --repeat`, each repeat is its own eval run: `it-<time>-llm`, `it-<time>-r2-llm` and so on. Columns: `top1_correct`, `top3_correct`, `origin_correct`, `abstained`, `recall_at_5`, `mrr`, `citation_valid_rate`, `fix_coverage`, `solution_score`, `latency_ms`, `llm_calls`, `tokens`.

## Root-cause categories

Origins and signals are those of the shop dataset unless marked (IT); [docs/IT_DATASET.md](docs/IT_DATASET.md) lists the IT ones.

| Category | Typical origin | Primary signal |
|---|---|---|
| DB_POOL_EXHAUSTION | payment-service | PAY-4012 |
| CACHE_TIMEOUT | redis-cache | REDIS-2001 slow commands → INV-5031 |
| TLS_CERT_EXPIRED | payment-service | TLS-4950 |
| BAD_CONFIG_DEPLOY | order-service | CFG-4001 + ORD-5001 after a deploy |
| THIRD_PARTY_TIMEOUT | ext-payment-provider | PAY-5041 (logged by payment-service) |
| MQ_CONSUMER_LAG | notification-service | NOTIF-4301; no user-facing errors |
| DISK_FULL | kafka-broker | KAFKA-1001 → ORD-5110 |
| MEMORY_LEAK_OOM | inventory-service | heap warnings, then SYS-1370 → GW-5030 |
| DNS_FAILURE | auth-service | NET-5300 |
| UPSTREAM_RATE_LIMIT | payment-service | PAY-4290 |
| AUTH_KEY_MISMATCH | auth-service | AUTH-4010 after a key rotation → GW-4011 |
| DB_MIGRATION_LOCK | postgres-payments | DB-5301 → PAY-5004 after a migration |
| ADDRESS_POOL_EXHAUSTED | dhcp-server (IT) | DHCP-5001 |
| CREDENTIAL_ATTACK | sso-idp (IT) | SSO-4290 |
| UNKNOWN | none | the evidence doesn't support a known category; the assistant must still name the origin |

## Error-code catalogue

These are the shop codes; the IT ones are in the same catalog, `src/rca/catalogs/demo.toml`, which holds every meaning. Each example is a line from the seed-42 dataset; numbers vary.

| Code | Service | Meaning | Example log message | Points to |
|---|---|---|---|---|
| GW-5020 | api-gateway | a service behind the gateway returned an error (HTTP 502) | Request failed: upstream order-service returned an error, sent HTTP 502 | |
| GW-5030 | api-gateway | a service behind the gateway is not available (HTTP 503) | Request failed: upstream order-service is not available, sent HTTP 503 | |
| GW-4011 | api-gateway | request refused because the login was not accepted (HTTP 401) | Request refused: auth-service did not accept the login, sent HTTP 401 | |
| GW-4290 | api-gateway | a client sent too many requests (HTTP 429; benign) | Client sent too many requests, sent HTTP 429 | |
| AUTH-4010 | auth-service | login token signature could not be verified | Could not verify the login token: it was signed with key k-2026-11, which is not in the current key set | |
| AUTH-4011 | auth-service | login token is not valid yet | Login token rejected: it is not valid yet (its start time is 122 s in the future) | |
| AUTH-4012 | auth-service | wrong username or password (benign) | Login failed: wrong username or password | |
| NET-5300 | auth-service | DNS lookup of a host name failed | Could not look up the address of redis-sessions.internal: DNS lookup failed (temporary failure in name resolution) | |
| ORD-5001 | order-service | order could not be built because a value was empty | named inside the CFG-4001 message, never logged as a code of its own | |
| ORD-5003 | order-service | a call to another service timed out | The call to payment-service timed out after 5012 ms | |
| ORD-5110 | order-service | order event could not be published | Could not publish the order event to kafka-broker | |
| ORD-4040 | order-service | order not found (benign) | Order lookup found no matching order | |
| CFG-4001 | order-service | a required configuration key is missing | Required configuration key ORDER_TAX_REGION is missing, so the order could not be built (ORD-5001 null reference) | |
| PAY-4012 | payment-service | no free database connection in time | Could not get a database connection within 5000 ms: the connection pool is full (10 of 10 in use) and 13 requests are waiting | |
| PAY-4290 | payment-service | payment provider refused the request (HTTP 429) | The payment provider refused the request with 429 Too Many Requests and asked us to retry after 30 s | |
| PAY-5004 | payment-service | database query timed out | The database query timed out after 3359 ms | postgres-payments |
| PAY-5041 | payment-service | payment provider did not respond in time | The payment provider did not respond within 5014 ms | ext-payment-provider |
| TLS-4950 | payment-service | secure (TLS) connection could not be set up | Secure connection to the payment provider failed: the TLS client certificate has expired | |
| INV-5031 | inventory-service | reading from the cache timed out | Reading from the cache timed out after 509 ms | |
| SYS-1370 | inventory-service | container killed because it ran out of memory | Out of memory: the container was killed (OOMKilled, memory limit 1Gi) | |
| NOTIF-4301 | notification-service | message consumer has fallen too far behind | Consumer lag: 5736 messages waiting on orders.created (alert above 5000) | |
| KAFKA-1001 | kafka-broker | broker disk is full | Could not write to orders.created-3: the disk is full (no space left on /var/lib/kafka) | |
| REDIS-2001 | redis-cache | cache command was slow (warning) | Slow cache command: GET stock:* took 2445 ms to answer | |
| DB-5301 | postgres-payments | query gave up waiting for a table lock | Gave up waiting for a lock on table charges: another session holds an ACCESS EXCLUSIVE lock | |
| DB-2001 | postgres-payments | database query was slow (benign warning) | Slow query on table charges took 458 ms | |

Lines without a code read the same way: `Health check passed`, `Memory use is at 70% of the 1Gi limit`,
`Disk usage of the Kafka log directory /var/lib/kafka is at 94%`, `Container restarted`,
`Request to inventory-service succeeded on retry after 1 attempt(s)`. Caller messages always name the
failing service as "call to X" or "upstream X": the correlation agent reads that phrase to follow the
blame downstream, and `tests/unit/test_log_wording.py` keeps it that way.

"Points to" marks codes that blame a dependency. Correlation uses it to name an external origin that has no logs of its own.

## Difficulty labels

| Label | Count (medium) | Construction |
|---|---|---|
| known | 10 | one scenario, normal noise |
| noisy | 8 | 3× background warnings/errors plus a red-herring deploy on an uninvolved service |
| cascading | 10 | origin two or more hops below the gateway |
| ambiguous | 6 | two concurrent faults (major + minor), or a fault plus an unrelated deploy on the gateway |
| unknown | 6 | clock skew on one auth host (AUTH-4011), or a deadlock in the inventory worker pool (latency only, no error code); no KB coverage |

## Files and generator settings

`rca-gen --seed <n> --scale small|medium|large [--domain it|shop] --out <dir>` writes the internal IT dataset by default (`--domain it`). The tables below describe the shop dataset (`--domain shop`); the IT services, codes, scenarios, counts and KB are in [docs/IT_DATASET.md](docs/IT_DATASET.md). The manifest records the domain.

It writes:

| File | Contents |
|---|---|
| raw/services.jsonl | the service catalogue |
| raw/logs.jsonl | log events, sorted by time (unmasked; masking happens in `rca-seed`) |
| raw/change_events.jsonl | change events |
| raw/incidents.jsonl | tickets, no labels |
| eval/ground_truth.jsonl | labels; loaded only into `eval` |
| kb/{known_issues,postmortems,runbooks,other}/*.md | 52 documents with YAML front-matter |
| manifest.json | seed, scale, counts, sha256 of every file |

| Scale | Hours | Incidents | Log lines (seed 42) | Changes | Min gap between windows |
|---|---|---|---|---|---|
| small | 10 | 5 | ~15.1 k | 8 | 45 min |
| medium | 72 | 40 | ~154 k | 67 | 60 min |
| large | 360 | 40 | ~780 k | 235 | 480 min |

About 2 % of lines carry fake PII (neutral example.com emails such as `customer.one.42@example.com`, published test card numbers, made-up +91 phones, JWTs, private IPs, user IDs), to test masking; none of it belongs to a person. The files in `data/` were generated before 2026-12-16 and still hold the older name-style addresses; the next regeneration replaces them. The database stores only masked placeholders. Five lines in five different incidents carry prompt-injection attempts (three at small scale).
