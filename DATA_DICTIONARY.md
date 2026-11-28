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
| message | text | log text, masked | `Timeout acquiring DB connection after 5021ms …` | **yes** | generator → masking |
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
| rca_reports | the final report of a run | `root_cause_category`, `origin_service`, `confidence`, `needs_review`, `evidence`, `solution`, `report` (full JSON) |
| human_reviews | one review | `decision` (`approved`/`corrected`/`rejected`), `corrected_category`, `corrected_origin`, `comments`, `reviewer` (`eval-auto` for harness approvals) |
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

| Code | Service | Meaning | Points to |
|---|---|---|---|
| GW-5020 | api-gateway | upstream returned an error (502) | |
| GW-5030 | api-gateway | upstream unavailable (503) | |
| GW-4011 | api-gateway | request rejected as unauthorised (401) | |
| GW-4290 | api-gateway | client rate limited (benign) | |
| AUTH-4010 | auth-service | token signature verification failed | |
| AUTH-4011 | auth-service | token not yet valid | |
| AUTH-4012 | auth-service | invalid credentials (benign) | |
| NET-5300 | auth-service | hostname resolution failed | |
| ORD-5001 | order-service | null reference while building order | |
| ORD-5003 | order-service | upstream call timed out | |
| ORD-5110 | order-service | failed to publish order event | |
| ORD-4040 | order-service | order not found (benign) | |
| CFG-4001 | order-service | required configuration key missing | |
| PAY-4012 | payment-service | timed out acquiring a DB connection | |
| PAY-4290 | payment-service | provider returned 429 | |
| PAY-5004 | payment-service | database query timed out | postgres-payments |
| PAY-5041 | payment-service | provider call timed out | ext-payment-provider |
| TLS-4950 | payment-service | TLS handshake failed | |
| INV-5031 | inventory-service | cache read timed out | |
| SYS-1370 | inventory-service | container OOMKilled | |
| NOTIF-4301 | notification-service | consumer lag above threshold | |
| KAFKA-1001 | kafka-broker | no space left on log directory | |
| REDIS-2001 | redis-cache | slow command (warning) | |
| DB-5301 | postgres-payments | lock wait timeout | |
| DB-2001 | postgres-payments | slow query (benign warning) | |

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
| small | 10 | 5 | ~15.4 k | 7 | 45 min |
| medium | 72 | 40 | ~154 k | 67 | 60 min |

About 2 % of lines carry fake PII (example.com emails, test card numbers, +91 phones, JWTs, private IPs, user IDs). Five lines in five different incidents carry prompt-injection attempts.
