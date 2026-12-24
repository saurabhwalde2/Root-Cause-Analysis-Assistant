"""Writes the knowledge base: known issues, postmortems, runbooks and a few distractor documents.

Uses its own random stream (seed + 1) and scenario templates only. It never sees incident
instances, so no incident ID, trace ID, timestamp or magnitude from the evaluation set can
appear here. The two hidden scenarios (clock skew, worker deadlock) are deliberately absent.
"""

import json
import random
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rca.data_gen.kb_resolutions import RESOLUTIONS
from rca.taxonomy import RootCauseCategory


@dataclass(frozen=True)
class Doc:
    """One knowledge-base document before it is rendered to Markdown."""

    doc_id: str
    doc_type: str  # known_issue | postmortem | runbook | other
    title: str
    services: tuple[str, ...]
    error_codes: tuple[str, ...]
    category: RootCauseCategory | None
    sections: tuple[tuple[str, str], ...]


FOLDERS = {
    "known_issue": "known_issues",
    "postmortem": "postmortems",
    "runbook": "runbooks",
    "other": "other",
}


def _pick(rng: random.Random, *options: str) -> str:
    """One of `options`, drawn from the KB generator's own random stream."""
    return rng.choice(options)


def _known_issues(rng: random.Random) -> list[Doc]:
    """The known-issue documents (KI-*), wording varied by the seeded stream."""

    def pick(*options: str) -> str:
        """Shorthand for _pick with this function's random stream."""
        return _pick(rng, *options)

    return [
        Doc(
            "KI-007",
            "known_issue",
            "Payment DB connection pool exhausted after config reset",
            ("payment-service", "postgres-payments"),
            ("PAY-4012",),
            RootCauseCategory.DB_POOL_EXHAUSTION,
            (
                (
                    "Symptoms",
                    f'{pick("Spike", "Sudden rise")} of PAY-4012 "Could not get a database '
                    'connection" on payment-service; ORD-5003 call timeouts in '
                    "order-service and 502s at the gateway. Pool metrics show every "
                    "connection busy and a growing queue.",
                ),
                (
                    "Root cause",
                    "Deployment templates can reset DB_POOL_MAX to the library default "
                    "(10). Normal peak load needs 40-50 connections, so the pool saturates within "
                    "minutes of the release.",
                ),
                ("Resolution", RESOLUTIONS["KI-007"]),
                (
                    "Verification",
                    "PAY-4012 rate returns to zero within five minutes; p95 latency of "
                    "/v1/charge drops below 400 ms.",
                ),
            ),
        ),
        Doc(
            "KI-010",
            "known_issue",
            "Payment DB pool held by long-running report queries",
            ("payment-service", "postgres-payments"),
            ("PAY-4012", "DB-2001"),
            RootCauseCategory.DB_POOL_EXHAUSTION,
            (
                (
                    "Symptoms",
                    "PAY-4012 errors during the nightly reconciliation window, preceded by "
                    "DB-2001 slow-query warnings lasting several minutes.",
                ),
                (
                    "Root cause",
                    "The reconciliation report runs on the primary and keeps connections "
                    "open for minutes, starving checkout traffic of pool slots.",
                ),
                ("Resolution", RESOLUTIONS["KI-010"]),
                (
                    "Verification",
                    "No DB-2001 bursts during the window; pool wait time under 50 ms.",
                ),
            ),
        ),
        Doc(
            "KI-003",
            "known_issue",
            "Inventory cache timeouts from a hot Redis shard",
            ("inventory-service", "redis-cache"),
            ("INV-5031", "REDIS-2001"),
            RootCauseCategory.CACHE_TIMEOUT,
            (
                (
                    "Symptoms",
                    "INV-5031 cache read timeouts in inventory-service with REDIS-2001 "
                    "slow-command warnings on one redis node; cart pages "
                    f"{pick('slow', 'sluggish')}, some checkouts fail with ORD-5003.",
                ),
                (
                    "Root cause",
                    "A popular product concentrates stock lookups on one key range, so a "
                    "single shard becomes the bottleneck and command latency climbs past "
                    "the 500 ms "
                    "client timeout.",
                ),
                ("Resolution", RESOLUTIONS["KI-003"]),
                (
                    "Verification",
                    "REDIS-2001 warnings stop; INV-5031 back to zero; cart p95 normal.",
                ),
            ),
        ),
        Doc(
            "KI-014",
            "known_issue",
            "Redis eviction storm after memory limit reached",
            ("redis-cache", "inventory-service", "auth-service"),
            ("INV-5031",),
            RootCauseCategory.CACHE_TIMEOUT,
            (
                ("Symptoms", "Cache misses jump, then INV-5031 timeouts while redis evicts keys."),
                (
                    "Root cause",
                    "maxmemory reached with an allkeys-lru policy; eviction work blocks "
                    "command processing.",
                ),
                ("Resolution", RESOLUTIONS["KI-014"]),
                ("Verification", "Evicted-keys rate flat; INV-5031 absent."),
            ),
        ),
        Doc(
            "KI-005",
            "known_issue",
            "Payment provider TLS handshake fails after certificate expiry",
            ("payment-service",),
            ("TLS-4950",),
            RootCauseCategory.TLS_CERT_EXPIRED,
            (
                (
                    "Symptoms",
                    "Every charge fails with TLS-4950 handshake errors in payment-service; "
                    "order-service reports ORD-5003 and the gateway returns 502.",
                ),
                (
                    "Root cause",
                    "The mutual-TLS client certificate used to call the payment provider "
                    "expired; renewal automation had been disabled.",
                ),
                ("Resolution", RESOLUTIONS["KI-005"]),
                ("Verification", "TLS-4950 stops immediately after restart; charges succeed."),
            ),
        ),
        Doc(
            "KI-002",
            "known_issue",
            "Order service fails when a release drops a required config key",
            ("order-service",),
            ("CFG-4001", "ORD-5001"),
            RootCauseCategory.BAD_CONFIG_DEPLOY,
            (
                (
                    "Symptoms",
                    'Right after an order-service release, CFG-4001 "Required configuration '
                    'key is missing" with ORD-5001 null reference errors; checkout '
                    "returns 502.",
                ),
                (
                    "Root cause",
                    "A config template change removed a key that the order builder reads "
                    "without a default.",
                ),
                ("Resolution", RESOLUTIONS["KI-002"]),
                ("Verification", "CFG-4001 and ORD-5001 disappear; order creation rate normal."),
            ),
        ),
        Doc(
            "KI-011",
            "known_issue",
            "Order crash loop after feature flag removed without default",
            ("order-service",),
            ("CFG-4001",),
            RootCauseCategory.BAD_CONFIG_DEPLOY,
            (
                (
                    "Symptoms",
                    "order-service pods restart repeatedly after a flag cleanup; CFG-4001.",
                ),
                ("Root cause", "Flag deleted from the flag service while code still required it."),
                ("Resolution", RESOLUTIONS["KI-011"]),
                ("Verification", "Pods stay up; no CFG-4001 for 15 minutes."),
            ),
        ),
        Doc(
            "KI-008",
            "known_issue",
            "Payment provider slow responses cause checkout timeouts",
            ("payment-service", "ext-payment-provider"),
            ("PAY-5041",),
            RootCauseCategory.THIRD_PARTY_TIMEOUT,
            (
                (
                    "Symptoms",
                    'PAY-5041 "The payment provider did not respond" after about five seconds; '
                    "no errors inside our own database or cache.",
                ),
                (
                    "Root cause",
                    "Degradation on the external payment provider side; our calls wait "
                    "for the full timeout.",
                ),
                ("Resolution", RESOLUTIONS["KI-008"]),
                (
                    "Verification",
                    "PAY-5041 rate falls after fail-over; provider status page green.",
                ),
            ),
        ),
        Doc(
            "KI-004",
            "known_issue",
            "Notification consumer lag delays confirmation emails",
            ("notification-service", "kafka-broker"),
            ("NOTIF-4301",),
            RootCauseCategory.MQ_CONSUMER_LAG,
            (
                (
                    "Symptoms",
                    "NOTIF-4301 consumer lag warnings growing steadily; customers report "
                    "late confirmation emails; no checkout errors.",
                ),
                (
                    "Root cause",
                    "Consumers fall behind when a slow email template render or a poison "
                    "message blocks a partition.",
                ),
                ("Resolution", RESOLUTIONS["KI-004"]),
                ("Verification", "Lag trends to zero; NOTIF-4301 clears."),
            ),
        ),
        Doc(
            "KI-006",
            "known_issue",
            "Inventory service memory leak leads to OOM kills",
            ("inventory-service",),
            ("SYS-1370",),
            RootCauseCategory.MEMORY_LEAK_OOM,
            (
                (
                    "Symptoms",
                    "Memory use warnings climbing for 10-20 minutes, then SYS-1370 OOMKilled "
                    "and restarts; the gateway returns intermittent 503s.",
                ),
                (
                    "Root cause",
                    "An unbounded in-process cache grows with each distinct product "
                    "queried until the container limit is hit.",
                ),
                ("Resolution", RESOLUTIONS["KI-006"]),
                ("Verification", "Heap flat over an hour; no SYS-1370."),
            ),
        ),
        Doc(
            "KI-012",
            "known_issue",
            "Inventory OOM during cache warm-up after scale-up",
            ("inventory-service",),
            ("SYS-1370",),
            RootCauseCategory.MEMORY_LEAK_OOM,
            (
                ("Symptoms", "New inventory pods are OOMKilled within a minute of starting."),
                ("Root cause", "Warm-up loads the full catalogue into memory at once."),
                ("Resolution", RESOLUTIONS["KI-012"]),
                ("Verification", "New pods reach ready without restarts."),
            ),
        ),
        Doc(
            "KI-009",
            "known_issue",
            "Payment provider rate limiting at peak traffic",
            ("payment-service", "ext-payment-provider"),
            ("PAY-4290",),
            RootCauseCategory.UPSTREAM_RATE_LIMIT,
            (
                (
                    "Symptoms",
                    'PAY-4290 "429 Too Many Requests" from the provider; order-service '
                    "retries amplify the load.",
                ),
                (
                    "Root cause",
                    "Our request rate exceeds the provider's per-merchant limit, often "
                    "made worse by retries without backoff.",
                ),
                ("Resolution", RESOLUTIONS["KI-009"]),
                ("Verification", "PAY-4290 under 0.1 % of calls."),
            ),
        ),
        Doc(
            "KI-001",
            "known_issue",
            "401 spike after signing key rotation without overlap",
            ("auth-service", "api-gateway"),
            ("AUTH-4010", "GW-4011"),
            RootCauseCategory.AUTH_KEY_MISMATCH,
            (
                (
                    "Symptoms",
                    "AUTH-4010 signature verification failures across all auth hosts and a "
                    "GW-4011 401 spike at the gateway straight after a key rotation.",
                ),
                (
                    "Root cause",
                    "The new signing key was published while tokens signed with the old "
                    "key were still live, and the old key was removed from the key set at once.",
                ),
                ("Resolution", RESOLUTIONS["KI-001"]),
                ("Verification", "AUTH-4010 returns to baseline; 401 rate normal."),
            ),
        ),
        Doc(
            "KI-013",
            "known_issue",
            "Gateway rejects tokens after key set cache goes stale",
            ("api-gateway", "auth-service"),
            ("GW-4011", "AUTH-4010"),
            RootCauseCategory.AUTH_KEY_MISMATCH,
            (
                ("Symptoms", "401s only on some gateway nodes after a key change."),
                ("Root cause", "Key set cached for 24 h on gateway nodes."),
                ("Resolution", RESOLUTIONS["KI-013"]),
                ("Verification", "401 rate equal across gateway nodes."),
            ),
        ),
    ]


def _runbooks() -> list[Doc]:
    """The runbooks: fixed text, no random choices."""
    return [
        Doc(
            "RB-DB-02",
            "runbook",
            "Runbook: payment database connection pool saturation",
            ("payment-service", "postgres-payments"),
            ("PAY-4012",),
            RootCauseCategory.DB_POOL_EXHAUSTION,
            (
                ("Symptoms", "Pool wait errors (PAY-4012) and rising checkout latency."),
                (
                    "Root cause",
                    "Check the effective DB_POOL_MAX on running pods and compare with the "
                    "intended value; look for recent releases or config changes.",
                ),
                ("Resolution", RESOLUTIONS["RB-DB-02"]),
                ("Verification", "Pool utilisation below 70 %; no PAY-4012 for 10 minutes."),
            ),
        ),
        Doc(
            "RB-DB-03",
            "runbook",
            "Runbook: blocking schema migration on payments database",
            ("postgres-payments", "payment-service"),
            ("DB-5301", "PAY-5004"),
            RootCauseCategory.DB_MIGRATION_LOCK,
            (
                (
                    "Symptoms",
                    "DB-5301 lock wait timeouts and PAY-5004 query timeouts shortly after a "
                    "migration starts.",
                ),
                ("Root cause", "A migration took an ACCESS EXCLUSIVE lock on a hot table."),
                ("Resolution", RESOLUTIONS["RB-DB-03"]),
                ("Verification", "No sessions waiting on locks; DB-5301 cleared."),
            ),
        ),
        Doc(
            "RB-CACHE-01",
            "runbook",
            "Runbook: cache latency and hot keys",
            ("redis-cache", "inventory-service"),
            ("INV-5031", "REDIS-2001"),
            RootCauseCategory.CACHE_TIMEOUT,
            (
                ("Symptoms", "Cache timeouts in callers and slow-command warnings in redis."),
                (
                    "Root cause",
                    "Use the slow log and key statistics to find hot keys or large values.",
                ),
                ("Resolution", RESOLUTIONS["RB-CACHE-01"]),
                ("Verification", "Command latency p99 under 10 ms."),
            ),
        ),
        Doc(
            "RB-TLS-01",
            "runbook",
            "Runbook: renewing outbound TLS client certificates",
            ("payment-service",),
            ("TLS-4950",),
            RootCauseCategory.TLS_CERT_EXPIRED,
            (
                ("Symptoms", "Handshake failures to an external partner."),
                ("Root cause", "Check certificate expiry dates in the secrets store."),
                ("Resolution", RESOLUTIONS["RB-TLS-01"]),
                ("Verification", "Handshakes succeed; expiry date more than 30 days away."),
            ),
        ),
        Doc(
            "RB-MQ-01",
            "runbook",
            "Runbook: consumer lag on order events",
            ("notification-service", "kafka-broker"),
            ("NOTIF-4301",),
            RootCauseCategory.MQ_CONSUMER_LAG,
            (
                ("Symptoms", "Lag warnings and delayed downstream effects such as emails."),
                ("Root cause", "Check consumer group state, per-partition lag and stuck offsets."),
                ("Resolution", RESOLUTIONS["RB-MQ-01"]),
                ("Verification", "Lag decreasing on every partition."),
            ),
        ),
        Doc(
            "RB-KAFKA-01",
            "runbook",
            "Runbook: broker disk usage",
            ("kafka-broker", "order-service"),
            ("KAFKA-1001", "ORD-5110"),
            RootCauseCategory.DISK_FULL,
            (
                (
                    "Symptoms",
                    "Disk usage warnings on a broker, then KAFKA-1001 append failures and "
                    "ORD-5110 publish errors in producers.",
                ),
                (
                    "Root cause",
                    "Retention set too long for current traffic, or a stuck log cleaner.",
                ),
                ("Resolution", RESOLUTIONS["RB-KAFKA-01"]),
                ("Verification", "Disk below 75 %; producers publishing without errors."),
            ),
        ),
        Doc(
            "RB-NET-01",
            "runbook",
            "Runbook: DNS resolution failures inside the cluster",
            ("auth-service",),
            ("NET-5300",),
            RootCauseCategory.DNS_FAILURE,
            (
                (
                    "Symptoms",
                    "NET-5300 resolve failures for internal hostnames; dependent calls fail.",
                ),
                (
                    "Root cause",
                    "Check the cluster DNS pods, upstream resolvers and recent network "
                    "policy changes.",
                ),
                ("Resolution", RESOLUTIONS["RB-NET-01"]),
                ("Verification", "Lookups succeed from an affected pod; NET-5300 stops."),
            ),
        ),
        Doc(
            "RB-DEPLOY-01",
            "runbook",
            "Runbook: rolling back a service release",
            ("order-service", "payment-service", "inventory-service"),
            (),
            None,
            (
                ("Symptoms", "Errors that start within minutes of a release."),
                ("Root cause", "Compare the release diff with the first errors."),
                ("Resolution", RESOLUTIONS["RB-DEPLOY-01"]),
                ("Verification", "Error rate back to the pre-release baseline."),
            ),
        ),
        Doc(
            "RB-K8S-01",
            "runbook",
            "Runbook: restarting pods safely",
            ("order-service", "payment-service", "inventory-service"),
            (),
            None,
            (
                ("Symptoms", "Pods unhealthy or holding bad state."),
                ("Root cause", "Confirm the restart will not drop in-flight payments."),
                ("Resolution", RESOLUTIONS["RB-K8S-01"]),
                ("Verification", "All pods ready; no error spike during the restart."),
            ),
        ),
        Doc(
            "RB-SEC-01",
            "runbook",
            "Runbook: rotating token signing keys",
            ("auth-service", "api-gateway"),
            ("AUTH-4010",),
            RootCauseCategory.AUTH_KEY_MISMATCH,
            (
                ("Symptoms", "Planned rotation of the JWT signing key."),
                ("Root cause", "Tokens signed with the old key stay valid until they expire."),
                ("Resolution", RESOLUTIONS["RB-SEC-01"]),
                ("Verification", "AUTH-4010 flat during and after the rotation."),
            ),
        ),
        Doc(
            "RB-PAY-02",
            "runbook",
            "Runbook: throttling calls to the payment provider",
            ("payment-service",),
            ("PAY-4290",),
            RootCauseCategory.UPSTREAM_RATE_LIMIT,
            (
                ("Symptoms", "Provider 429 responses."),
                ("Root cause", "Check the provider limit and our current call rate."),
                ("Resolution", RESOLUTIONS["RB-PAY-02"]),
                ("Verification", "429 responses under 0.1 %."),
            ),
        ),
        Doc(
            "RB-OBS-01",
            "runbook",
            "Runbook: following a request across services",
            ("api-gateway",),
            (),
            None,
            (
                ("Symptoms", "An error at the edge with an unclear source."),
                (
                    "Root cause",
                    "Take the correlation ID from a failing gateway line and list every "
                    "span with it, oldest first. The first failing span is usually the cause; the "
                    "loudest service usually is not.",
                ),
                ("Resolution", RESOLUTIONS["RB-OBS-01"]),
                ("Verification", "The owner confirms the failure in their service."),
            ),
        ),
    ]


# (category, primary id, services, codes, title, past causes) -> postmortems
_PM_SPECS = (
    (
        RootCauseCategory.DB_POOL_EXHAUSTION,
        "PM-2025-031",
        ("payment-service", "postgres-payments"),
        ("PAY-4012",),
        "Checkout outage: payment DB pool exhausted",
        (
            "a release template reset the pool size to {n}",
            "a reporting job held connections",
            "a connection leak in the refund path",
            "pool size halved during a node migration",
        ),
    ),
    (
        RootCauseCategory.BAD_CONFIG_DEPLOY,
        "PM-2025-014",
        ("order-service",),
        ("CFG-4001",),
        "Order placement failure after release",
        (
            "a config key renamed in one environment only",
            "a flag removed before the code change",
            "a malformed YAML value accepted by the pipeline",
        ),
    ),
    (
        RootCauseCategory.DISK_FULL,
        "PM-2025-022",
        ("kafka-broker", "order-service"),
        ("KAFKA-1001",),
        "Order events lost: broker disk full",
        (
            "retention raised to {n} days on a busy topic",
            "the log cleaner stalled for a day",
            "a debug topic left with unbounded retention",
        ),
    ),
    (
        RootCauseCategory.MEMORY_LEAK_OOM,
        "PM-2025-008",
        ("inventory-service",),
        ("SYS-1370",),
        "Intermittent 503s: inventory OOM kills",
        (
            "an in-process snapshot cache grew without bound",
            "a large catalogue import kept objects alive",
            "a library upgrade changed cache defaults",
        ),
    ),
    (
        RootCauseCategory.AUTH_KEY_MISMATCH,
        "PM-2025-017",
        ("auth-service", "api-gateway"),
        ("AUTH-4010",),
        "Mass logout after key rotation",
        (
            "the old key removed without overlap",
            "the gateway key cache not refreshed",
            "the wrong key set published to production",
        ),
    ),
    (
        RootCauseCategory.DB_MIGRATION_LOCK,
        "PM-2025-040",
        ("postgres-payments", "payment-service"),
        ("DB-5301",),
        "Payment timeouts during schema migration",
        (
            "an index build without CONCURRENTLY",
            "a column type change rewrote a hot table",
            "a migration ran during peak instead of the night window",
            "two migrations queued on the same lock",
        ),
    ),
)


def _postmortems(rng: random.Random) -> list[Doc]:
    """Postmortems (PM-2025-*): one or more per category, each with its own cause."""
    docs: list[Doc] = []
    used = {spec[1] for spec in _PM_SPECS}
    for category, primary, services, codes, title, causes in _PM_SPECS:
        for i, cause in enumerate(causes):
            if i == 0:
                doc_id = primary
            else:
                num = rng.choice([n for n in range(1, 60) if f"PM-2025-{n:03d}" not in used])
                doc_id = f"PM-2025-{num:03d}"
                used.add(doc_id)
            month = rng.randint(1, 10)
            past_inc = f"INC-{rng.randint(1100, 1899)}"
            minutes = rng.randint(18, 95)
            reason = cause.format(n=rng.choice((8, 12, 14, 30)))
            docs.append(
                Doc(
                    doc_id,
                    "postmortem",
                    f"{title} ({2025}-{month:02d})",
                    services,
                    codes,
                    category,
                    (
                        (
                            "Symptoms",
                            f"{past_inc}: {', '.join(codes)} errors for about {minutes} "
                            f"minutes; customer impact on {services[0]} flows.",
                        ),
                        ("Root cause", f"The trigger was {reason}."),
                        (
                            "Resolution",
                            _pick(
                                rng,
                                "Rolled back and corrected the setting.",
                                "Reverted the change and restarted the affected pods.",
                                "Applied the runbook steps and added an alert.",
                            ),
                        ),
                        (
                            "Verification",
                            "Error rate back to baseline; follow-up action items "
                            "tracked in the team board.",
                        ),
                    ),
                )
            )
    return docs


def _distractors() -> list[Doc]:
    """General documents that match no failure, so search has something to skip."""

    def doc(n: int, title: str, body: str) -> Doc:
        """A distractor document with a single Overview section."""
        return Doc(f"DOC-{n:03d}", "other", title, (), (), None, (("Overview", body),))

    return [
        doc(
            1,
            "On-call handbook",
            "Acknowledge pages within 5 minutes. Declare an incident when "
            "customer impact is confirmed. Keep a timeline in the incident channel.",
        ),
        doc(
            2,
            "Release calendar",
            "Releases go out Tuesday to Thursday between 10:00 and 16:00. "
            "Freeze periods are announced two weeks ahead.",
        ),
        doc(
            3,
            "Logging conventions",
            "Error codes use a service prefix and four digits, for "
            "example ORD-5003. Every request carries a correlation ID.",
        ),
        doc(
            4,
            "Service ownership",
            "Payments: team-payments. Orders: team-orders. Identity: "
            "team-identity. Platform services (cache, broker): team-platform.",
        ),
        doc(
            5,
            "Capacity review",
            "Peak checkout traffic grows about 8 % per quarter. Database "
            "and cache capacity are reviewed every quarter.",
        ),
        doc(
            6,
            "Incident severity definitions",
            "SEV1: full outage of a core flow. SEV2: partial "
            "outage or major degradation. SEV3: minor impact with a workaround.",
        ),
    ]


def render(doc: Doc) -> str:
    """Return the Markdown text (YAML front-matter + sections) for a document."""

    def yaml_list(items: tuple[str, ...]) -> str:
        """A tuple as an inline YAML list."""
        return "[" + ", ".join(items) + "]"

    lines = [
        "---",
        f"doc_id: {doc.doc_id}",
        f"doc_type: {doc.doc_type}",
        f"title: {json.dumps(doc.title)}",  # quoted: titles may contain colons
        f"services: {yaml_list(doc.services)}",
        f"error_codes: {yaml_list(doc.error_codes)}",
        f"category: {doc.category.value if doc.category else ''}",
        "---",
    ]
    for heading, body in doc.sections:
        lines += [f"## {heading}", body, ""]
    return "\n".join(lines).rstrip() + "\n"


def build_kb(rng: random.Random) -> list[Doc]:
    """Return all 52 documents in a stable order."""
    return _known_issues(rng) + _postmortems(rng) + _runbooks() + _distractors()


def write_kb(
    rng: random.Random,
    out: Path,
    build: Callable[[random.Random], list[Doc]] = build_kb,
) -> list[Path]:
    """Write every document `build` returns (the shop's by default) under
    `out/<folder>/<doc_id>.md`; return the paths written."""
    paths = []
    for doc in build(rng):
        path = out / FOLDERS[doc.doc_type] / f"{doc.doc_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(doc), encoding="utf-8", newline="\n")
        paths.append(path)
    return paths
