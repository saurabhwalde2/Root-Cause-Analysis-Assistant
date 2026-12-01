# Data dictionary

The meaning of every table, column, code and label. The DDL is in [db/init/02_schema.sql](db/init/02_schema.sql), and grants are in [db/init/03_grants.sql](db/init/03_grants.sql). **PII?** says whether a column can hold personal data *before* masking. Everything is masked at ingestion.

## app: observed system

### app.services
| Column | Type | Meaning | Example | PII? | Source |
|---|---|---|---|---|---|
| service_id | text PK | service name | `payment-service` | no | `taxonomy.SERVICES` |
| tier | text | `edge`, `core`, `data` or `external` | `core` | no | taxonomy |
| owner_team | text | team to escalate to | `team-payments` | no | taxonomy |
| depends_on | text[] | direct downstream dependencies | `{postgres-payments,ext-payment-provider}` | no | taxonomy |

`ext-payment-provider` is a row with tier `external`. It emits no logs; its failures show up in payment-service.

### app.log_events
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
| attrs | jsonb | endpoint, version, and sometimes customer email / phone / client IP / user_id; masked | `{"endpoint":"/v1/charge","version":"2.14.0"}` | **yes** | generator → masking |
| dataset_tag | text | opaque ID of the incident window the line falls in; null outside windows. **Not readable by `rca_app` or `rca_agent_ro`.** | `W-3fa2` | no | generator |

### app.change_events
| Column | Type | Meaning | Example |
|---|---|---|---|
| change_id | text PK | numbered in time order; cited as `chg:<id>` | `CHG-311` |
| ts | timestamptz | when the change went live | |
| service_id | text FK | changed service | `payment-service` |
| change_type | text | `deploy` `config` `feature_flag` `key_rotation` `migration` | `deploy` |
| version | text | new version for deploys; null otherwise | `2.14.0` |
| details | jsonb | config diff, notes, author; masked | `{"config_diff":{"DB_POOL_MAX":["50","10"]}}` |

About 70 % of changes are unrelated to any incident.

### app.incidents
| Column | Type | Meaning | PII? |
|---|---|---|---|
| incident_id | text PK | `INC-` + 4–6 digits | no |
| title, symptom | text | ticket text as a user would write it, never with category names; masked | **yes** (reporter emails) |
| reported_at | timestamptz | when the ticket was raised (UTC); the analysis window is computed from it | no |
| severity | text | `SEV1`…`SEV4` | no |
| window_start, window_end | timestamptz | set by intake_guard at analysis time | no |
| affected_services | text[] | what the reporter saw failing | no |

## app: assistant runs

| Table | Grain | Key columns |
|---|---|---|
| analysis_runs | one run of the graph | `run_mode` (`demo`/`eval`/`test`), `status`, `model_name`, `llm_calls` (logical calls, cache hits included), `tokens_in/out/thinking`, `rate_limit_wait_ms`, `latency_ms` (analysis time: written when the run completes or pauses for review, never including the reviewer's time), `used_fallback`, `deterministic`, `error` |
| agent_steps | one node execution | `agent_name`, `status` (`ok`/`fallback`/`skipped`/`error`), `output` (jsonb), `reason` (why a specialist ran), `llm_calls`, tokens, `duration_ms` |
| tool_calls | one tool call | `tool_name`, `args`, `rows_returned`, `allowed`, `duration_ms`, `error` |
| llm_calls | one request sent to Gemini (cache hits flagged) | `task`, `model`, `attempt`, `cached`, `valid_first_try`, `repaired`, tokens, `latency_ms`, `wait_ms`, `usage_date_pt` (Pacific date: the quota day) |
| rca_reports | the final report of a run | `root_cause_category`, `origin_service`, `confidence`, `needs_review`, `evidence`, `solution`, `report` (full JSON; each `recommended_fix` step has `order`, `action`, `risk`, and optional `where`, `how`, `check`, `source_ref`) |
| human_reviews | one review | `decision` (`approved`/`corrected`/`rejected`), `corrected_category`, `corrected_origin`, `comments`, `reviewer` (`local-user` from the UI, `rca-eval` for harness approvals) |
| llm_cache | one cached response | `cache_key` (sha256 of model, prompt version, inputs, schema, tools, thinking level), `response`, `hits` |

## kb

| Table | Column | Meaning |
|---|---|---|
| documents | doc_id | `KI-007`, `PM-2025-031`, `RB-DB-02`, `DOC-003` |
| | doc_type | `known_issue` `postmortem` `runbook` `other` |
| | service_ids, error_codes | from front-matter; `error_codes` drives the exact-match boost |
| | category | root-cause category, or null for general documents |
| | content_sha256 | makes re-ingestion idempotent |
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
| split | `dev` (15, tuning) or `test` (25, reporting) |
| scenario_type | scenario key, e.g. `db_pool_after_config_reset` |
| difficulty | see below |
| root_cause_category | the correct category (`UNKNOWN` for hidden causes) |
| acceptable_categories | also-acceptable answers (ambiguous cases, config-reset pool exhaustion) |
| origin_service | where the fault starts |
| key_fix_actions | short labels the recommended fix should cover |
| relevant_doc_ids | primary KB documents for Recall@5 / MRR |
| hidden_cause | for unknown scenarios only |

### eval.results
One row per (eval run, incident): `top1_correct`, `top3_correct`, `origin_correct`, `abstained`, `recall_at_5`, `mrr`, `citation_valid_rate`, `fix_coverage`, `solution_score`, `latency_ms`, `llm_calls`, `tokens`.

## Root-cause categories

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
| UNKNOWN | — | the evidence doesn't support a known category; the assistant must still name the origin |

## Error-code catalogue

Meanings match `taxonomy.py`. The example is a real line from the seed-42 dataset; numbers vary.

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

`rca-gen --seed <n> --scale small|medium --out <dir>` writes:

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

About 2 % of lines carry fake PII (example.com emails, test card numbers, +91 phones, JWTs, private IPs, user IDs). Five lines in five different incidents carry prompt-injection attempts (three at small scale).
