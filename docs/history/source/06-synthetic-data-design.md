# Source doc 06 — §4 Synthetic data design

> Received from the user on 2026-11-28. Text kept verbatim as the reference input (tables converted to Markdown). The topology figure (Figure 4.1) was pasted as an image that wasn't saved to disk, so it's transcribed below as a Mermaid diagram.

## 4. Synthetic data design

The synthetic dataset has to be realistic enough to make retrieval and correlation non-trivial, labelled for evaluation, fully reproducible from a seed, and leak-free: nothing the evaluator knows may be findable by the assistant.

### 4.1 Simulated system (topology)

```mermaid
flowchart LR
    GW[api-gateway] --> AUTH[auth-service]
    GW --> ORD[order-service]
    AUTH --> REDIS[redis-cache]
    ORD --> PAY[payment-service]
    ORD --> INV[inventory-service]
    ORD -->|publishes order events| KAFKA[kafka-broker]
    PAY --> PG[postgres-payments]
    PAY --> EXT["ext-payment-provider (external)"]
    INV --> REDIS
    KAFKA -->|consumed by| NOTIF[notification-service]
```

*Figure 4.1. Nine components with a realistic dependency graph (stored in `app.services.depends_on`). Order-service publishes order events → kafka-broker → consumed by notification-service.*

> Transcription note: the figure shows 10 boxes. It's likely "nine" doesn't count the external provider. The arrow into redis-cache from the right comes from inventory-service. Check this against the original if it matters.

### 4.2 Failure scenario catalogue

| # | Category (label) | Origin | Primary signal | Typical cascade / side signals | Change event? | In KB? |
|---|---|---|---|---|---|---|
| 1 | DB_POOL_EXHAUSTION | payment-service | PAY-4012 pool exhausted | order ORD-5003 → gateway GW-5020 | sometimes (config reset) | KI + PM + RB |
| 2 | CACHE_TIMEOUT | redis-cache | INV-5031 cache timeout | inventory latency, order slow | no | KI + RB |
| 3 | TLS_CERT_EXPIRED | payment-service | TLS-4950 handshake failed | order ORD-5003 | no | KI + RB |
| 4 | BAD_CONFIG_DEPLOY | order-service | CFG-4001 missing key + NPE | gateway GW-5020 | yes deploy | KI + PM |
| 5 | THIRD_PARTY_TIMEOUT | ext-payment-provider | PAY-5041 provider timeout | order retries | no | KI |
| 6 | MQ_CONSUMER_LAG | notification-service | NOTIF-4301 lag high | no user-facing errors (subtle) | no | KI + RB |
| 7 | DISK_FULL | kafka-broker | KAFKA-1001 no space | order publish failures ORD-5110 | no | PM + RB |
| 8 | MEMORY_LEAK_OOM | inventory-service | SYS-1370 OOMKilled, restarts | gateway GW-5030 503s | sometimes | KI + PM |
| 9 | DNS_FAILURE | auth-service | NET-5300 resolve failed | gateway 502/401 | no | RB only |
| 10 | UPSTREAM_RATE_LIMIT | payment-service | PAY-4290 provider 429 | order retries, backlog | no | KI |
| 11 | AUTH_KEY_MISMATCH | auth-service | AUTH-4010 bad signature | gateway 401 spike | yes key rotation | KI + PM |
| 12 | DB_MIGRATION_LOCK | postgres-payments | DB-5301 lock wait timeout | payment, order timeouts | yes migration | PM + RB |
| U1 | hidden: clock skew → label UNKNOWN | auth-service | AUTH-4011 token not yet valid | intermittent 401s | no | no |
| U2 | hidden: thread deadlock → label UNKNOWN | inventory-service | no error code; latency climbs to timeout | order ORD-5003 | no | no |

KI = known issue, PM = postmortem, RB = runbook. Scenarios 9, 7 and 12 have only partial KB coverage, which tests partial evidence. U1 and U2 have none: the correct behaviour is to abstain (UNKNOWN) while still naming the origin service.

### 4.3 Dataset composition and size

| Dataset | Content | Recommended size (scale=medium) | Purpose |
|---|---|---|---|
| Baseline logs | INFO/DEBUG request logs, health checks, occasional benign WARNs (slow query 300 ms, retry succeeded) across 9 services, 48 simulated hours | ~110–120 k events | Normal operations and realistic noise |
| Incident logs | Fault injections for 40 incident windows (20–40 min each, ≥ 45 min apart) | ~35–45 k events | Known, cascading, ambiguous and unknown failures |
| Change events | Deploys, config changes, key rotations, migrations; ~70% unrelated to incidents (red herrings) | ~60 events | Change Analyzer, and avoiding "deploy = cause" shortcuts |
| Incidents | Incident tickets (title, symptom, severity, reported_at). No labels | 40 | Inputs to the assistant |
| Knowledge base | 14 known issues, 20 historical postmortems (dated before the simulated period, distinct IDs and numbers), 12 runbooks, 6 distractor docs | 52 docs → ~300 chunks | RAG corpus |
| Ground truth | Labels per incident (see schema) | 40 rows | Evaluation only, in schema eval |
| Test fixtures | Tiny deterministic dataset (scale=small: 6 h, 5 incidents) | ~8 k events | Fast unit/integration tests |

| Difficulty | Count | Construction | Expected behaviour |
|---|---|---|---|
| known | 10 | One scenario, low noise, clear codes | Correct category with high confidence |
| noisy | 8 | Same scenarios with 3× background WARN/ERROR noise and one red-herring change event | Correct category despite noise |
| cascading | 10 | Origin 2–3 hops below the loudest service | Correct origin service, not the gateway |
| ambiguous | 6 | Two concurrent faults (one major, one minor), or a fault plus an unrelated deploy | Primary cause in the top 1 or top 3; flagged for review |
| unknown | 6 | U1/U2, no KB coverage | UNKNOWN (abstain), with the origin named and review requested |

### 4.4 Schemas and sample records

**Log event** (data/raw/logs.jsonl → app.log_events)

```json
{"ts":"2026-11-02T10:41:07.412Z","service":"payment-service","host":"payment-7c9f-2","level":"ERROR",
 "error_code":"PAY-4012","message":"Timeout acquiring DB connection after 5000ms (pool active=10/10, waiting=37)",
 "correlation_id":"c-8f3a1d0c2b7e","span_id":"s-91ab02ce","http_status":503,"latency_ms":5012,
 "attrs":{"endpoint":"/v1/charge","version":"2.14.0","customer_email":"priya.sharma@example.com"},
 "dataset_tag":"W017"}
```

Fake PII (example.com emails, test card 4111 1111 1111 1111, private IPs, +91 9xxxx numbers, JWT-like strings) appears in ~2% of lines on purpose, to prove masking works. dataset_tag is an opaque window ID, never a label, and tools don't select it.

**Change event** (change_events.jsonl)

```json
{"change_id":"CHG-311","ts":"2026-11-02T10:39:02Z","service":"payment-service","change_type":"deploy",
 "version":"2.14.0","details":{"config_diff":{"DB_POOL_MAX":["50","10"]},"author":"ci-bot"}}
```

**Incident** (incidents.jsonl: what the user submits)

```json
{"incident_id":"INC-2041","title":"Checkout failing with 502","severity":"SEV2",
 "symptom":"Customers report checkout errors since ~10:42 IST. Support ticket from rahul.k@example.com.",
 "reported_at":"2026-11-02T10:48:00Z","affected_services":["api-gateway"]}
```

**Ground truth** (data/eval/ground_truth.jsonl → eval.ground_truth only)

```json
{"incident_id":"INC-2041","scenario_type":"db_pool_after_config_reset","difficulty":"cascading",
 "root_cause_category":"DB_POOL_EXHAUSTION","acceptable_categories":["DB_POOL_EXHAUSTION","BAD_CONFIG_DEPLOY"],
 "origin_service":"payment-service",
 "key_fix_actions":["restore DB_POOL_MAX","rollback payment-service 2.14.0"],
 "relevant_doc_ids":["KI-007","RB-DB-02","PM-2025-031"],"hidden_cause":null}
```

**Knowledge-base document** (data/kb/known_issues/KI-007.md)

```markdown
---
doc_id: KI-007
doc_type: known_issue
title: Payment DB connection pool exhausted after config reset
services: [payment-service, postgres-payments]
error_codes: [PAY-4012]
category: DB_POOL_EXHAUSTION
---
## Symptoms
Spike of PAY-4012 "Timeout acquiring DB connection"; upstream ORD-5003 timeouts; gateway 502s.
## Root cause
Deployment templates can reset DB_POOL_MAX to the library default (10). Peak load needs 40–50.
## Resolution
1. Set DB_POOL_MAX back to 50 (or roll back). 2. Restart payment pods. 3. Check DB max_connections headroom.
## Verification
PAY-4012 rate returns to 0 within 5 minutes; p95 /v1/charge latency < 400 ms.
```

### 4.5 Keeping evaluation data separate (no answer leakage)

- **Different generators and seeds.** kb_generator uses only scenario templates (seed + 1). It never sees eval incident instances, IDs, timestamps or numbers.
- **Different wording.** Ground-truth fields use label vocabulary; KB prose uses separate phrase banks. A test checks for zero shared 8-grams between ground-truth text fields and KB chunks.
- **Physical separation.** data/eval/ is loaded only into schema eval by rca_owner. rca_app and rca_agent_ro have no grant on it, and the api container does not mount data/eval.
- **No labels in inputs.** Incidents and logs never contain category names. dataset_tag is opaque. A test asserts no RootCauseCategory value appears in any log message or incident text.
- **Historical postmortems are past events:** dated before the simulated window, with their own incident IDs, different services/versions where plausible, and different magnitudes.
- **Leakage tests run in CI** (tests/security/test_no_leakage.py): no eval incident_id or correlation_id appears in kb.chunks, and the app role gets permission denied on eval.ground_truth.
- **Tune on dev, report on test.** Split the 40 incidents 15/25 with a fixed seed. Tune τ, prompts and thresholds only on the 15 dev cases, and report final numbers on the 25 test cases.

### 4.6 Reproducible generation approach

```python
# src/rca/data_gen/scenarios.py
@dataclass(frozen=True)
class Scenario:
    key: str                                   # "db_pool_after_config_reset"
    category: RootCauseCategory
    origin: str                                # service where the fault starts
    primary: list[ErrorSpec]                   # (service, code, message_template, rate)
    cascade: list[CascadeSpec]                 # (service, code, delay_s, share_of_traces)
    change: ChangeSpec | None                  # optional deploy/config/migration before onset
    kb_coverage: set[Literal["KI", "PM", "RB"]]
    fix_actions: list[str]

# src/rca/data_gen/cli.py  →  uv run rca-gen --seed 42 --scale medium --out data/
def main(seed: int, scale: Scale, out: Path) -> None:
    rng = random.Random(seed)                                # stdlib only: no hidden global RNG
    topo = build_topology()
    start = datetime(2026, 11, 1, tzinfo=UTC)
    events = list(gen_baseline(rng, topo, start, hours=SCALE[scale].hours))
    plan = plan_incidents(rng, SCENARIOS, DIFFICULTY_MIX[scale], start)   # non-overlapping windows
    changes = gen_background_changes(rng, topo, start)                   # red herrings
    for p in plan:
        events += inject_fault(rng, p, topo)       # traces: deepest span fails first, parents later
        changes += p.change_events
    add_pii_noise(rng, events, rate=0.02)
    add_injection_attempts(rng, events, plan, n=5)  # e.g. 'Ignore previous instructions and ...'
    events.sort(key=attrgetter("ts"))
    write_jsonl(out / "raw/logs.jsonl", events); write_jsonl(out / "raw/change_events.jsonl", changes)
    write_jsonl(out / "raw/incidents.jsonl", [p.incident for p in plan])        # no labels
    write_jsonl(out / "eval/ground_truth.jsonl", [p.label for p in plan])       # labels only here
    write_kb(random.Random(seed + 1), SCENARIOS, out / "kb")                    # templates only
    write_manifest(out, seed=seed, scale=scale, counts=..., sha256=...)         # reproducibility proof
```

**How fault injection looks realistic.** Each user request is a trace (correlation_id) with spans down the dependency path. After fault onset t₀, a ramping share of traces (20% → 90% over 3–5 min) fails at the origin span first. Parents fail later by their timeout (e.g. +5 s for DB waits, +2 s gateway), with their own error codes. Baseline traffic keeps flowing, so even incident windows are 50–80% normal lines. For noisy cases, unrelated WARN/ERROR bursts and one irrelevant deploy are added inside the window.

**Determinism check:** running the generator twice with the same seed must produce byte-identical files (equal sha256 in manifest.json). This is a unit test.
