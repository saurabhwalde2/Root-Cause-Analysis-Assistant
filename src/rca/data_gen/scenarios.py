"""The failure scenarios: 12 known categories and 2 hidden ones that must be answered UNKNOWN.

A scenario describes how a fault starts (`Fault`), what each upstream caller logs when it sees
the failure (`Echo`), an optional change event shortly before onset, the ticket wording, and
which knowledge-base documents cover it. Ticket text never contains category names.
"""

from dataclasses import dataclass, field
from typing import Literal

from rca.taxonomy import RootCauseCategory, ServiceId, Severity


@dataclass(frozen=True)
class Echo:
    """What a caller logs when a downstream call fails or times out."""

    code: str | None
    message: str  # may use {child} and {ms}
    http_status: int
    level: Literal["WARN", "ERROR"] = "ERROR"


@dataclass(frozen=True)
class Fault:
    """Where a fault starts, which span misbehaves and how."""

    origin: ServiceId  # ground-truth origin
    fail_at: ServiceId  # whose span misbehaves (differs from origin only for external deps)
    mode: Literal["error", "slow", "none"]
    code: str | None = None
    message: str = ""
    delay_ms: tuple[int, int] = (5, 40)  # error: span start -> error; slow: hang duration
    endpoint: str | None = None  # restrict to one endpoint of fail_at
    host: str | None = None  # restrict to one host of fail_at
    origin_logs: bool = True  # False when the origin is down and can't log
    max_share: float = 0.9
    echoes: dict[ServiceId, Echo] = field(default_factory=dict)
    side: str | None = None  # extra signal generator name (see log_generator.SIDE_SIGNALS)


@dataclass(frozen=True)
class ChangeSpec:
    """A change that may precede a scenario (a cause or a red herring)."""

    probability: float
    service: ServiceId
    change_type: Literal["deploy", "config", "feature_flag", "key_rotation", "migration"]
    details: dict
    bump_version: bool = True


@dataclass(frozen=True)
class Scenario:
    """A failure type: its category, fault, ticket wording, fix and KB documents."""

    key: str
    category: RootCauseCategory
    fault: Fault
    severity: Severity
    titles: tuple[str, ...]
    symptoms: tuple[str, ...]  # "{since}" is replaced by the approximate onset time (UTC)
    affected: tuple[ServiceId, ...]
    fix_actions: tuple[str, ...]
    kb_docs: tuple[str, ...]  # primary KB documents (relevant_doc_ids)
    change: ChangeSpec | None = None
    hidden_cause: str | None = None


# Caller messages name the failing service as "call to X" or "upstream X"; the
# correlation agent reads that phrase to follow the blame downstream.
GW_502 = Echo("GW-5020", "Request failed: upstream {child} returned an error, sent HTTP 502", 502)
GW_503 = Echo("GW-5030", "Request failed: upstream {child} is not available, sent HTTP 503", 503)
GW_401 = Echo("GW-4011", "Request refused: {child} did not accept the login, sent HTTP 401", 401)
ORD_TIMEOUT = Echo("ORD-5003", "The call to {child} timed out after {ms} ms", 504)

SCENARIOS: dict[str, Scenario] = {
    scenario.key: scenario
    for scenario in (
        Scenario(
            key="db_pool_after_config_reset",
            category=RootCauseCategory.DB_POOL_EXHAUSTION,
            fault=Fault(
                ServiceId.PAYMENT_SERVICE,
                ServiceId.PAYMENT_SERVICE,
                "error",
                "PAY-4012",
                "Could not get a database connection within 5000 ms: the connection pool is "
                "full ({pool} of {pool} in use) and {waiting} requests are waiting",
                (5000, 5050),
                endpoint="/v1/charge",
                echoes={ServiceId.ORDER_SERVICE: ORD_TIMEOUT, ServiceId.API_GATEWAY: GW_502},
            ),
            severity=Severity.SEV2,
            titles=("Checkout failing with 502", "Payments failing at checkout"),
            symptoms=(
                "Customers report checkout errors (HTTP 502) since ~{since} UTC.",
                "Checkout is returning 502 for many users since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY,),
            fix_actions=("restore DB_POOL_MAX", "rollback payment-service deploy"),
            kb_docs=("KI-007", "RB-DB-02", "PM-2025-031"),
            change=ChangeSpec(
                0.6,
                ServiceId.PAYMENT_SERVICE,
                "deploy",
                {"config_diff": {"DB_POOL_MAX": ["50", "10"]}, "author": "ci-bot"},
            ),
        ),
        Scenario(
            key="cache_hot_shard_timeouts",
            category=RootCauseCategory.CACHE_TIMEOUT,
            fault=Fault(
                ServiceId.REDIS_CACHE,
                ServiceId.REDIS_CACHE,
                "slow",
                "REDIS-2001",
                "Slow cache command: GET stock:* took {ms} ms to answer",
                (700, 2600),
                endpoint="GET stock",
                max_share=0.7,
                echoes={
                    ServiceId.INVENTORY_SERVICE: Echo(
                        "INV-5031", "Reading from the cache timed out after {ms} ms", 504
                    ),
                    ServiceId.ORDER_SERVICE: ORD_TIMEOUT,
                    ServiceId.API_GATEWAY: GW_502,
                },
            ),
            severity=Severity.SEV2,
            titles=("Cart and checkout slow, some failures", "Slow cart pages"),
            symptoms=(
                "Cart pages are very slow and some checkouts fail since ~{since} UTC.",
                "Users report the cart timing out intermittently since around {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.INVENTORY_SERVICE),
            fix_actions=("rebalance hot cache keys", "increase cache capacity"),
            kb_docs=("KI-003", "RB-CACHE-01"),
        ),
        Scenario(
            key="payment_tls_cert_expired",
            category=RootCauseCategory.TLS_CERT_EXPIRED,
            fault=Fault(
                ServiceId.PAYMENT_SERVICE,
                ServiceId.PAYMENT_SERVICE,
                "error",
                "TLS-4950",
                "Secure connection to the payment provider failed: the TLS client "
                "certificate has expired",
                (20, 60),
                endpoint="/v1/charge",
                max_share=0.97,
                echoes={ServiceId.ORDER_SERVICE: ORD_TIMEOUT, ServiceId.API_GATEWAY: GW_502},
            ),
            severity=Severity.SEV1,
            titles=("All card payments failing", "Checkout down for card payments"),
            symptoms=(
                "Every card payment fails at checkout since ~{since} UTC.",
                "No card payments are going through since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.PAYMENT_SERVICE),
            fix_actions=("renew client certificate", "restart payment-service"),
            kb_docs=("KI-005", "RB-TLS-01"),
        ),
        Scenario(
            key="order_missing_config_key",
            category=RootCauseCategory.BAD_CONFIG_DEPLOY,
            fault=Fault(
                ServiceId.ORDER_SERVICE,
                ServiceId.ORDER_SERVICE,
                "error",
                "CFG-4001",
                "Required configuration key ORDER_TAX_REGION is missing, so the order "
                "could not be built (ORD-5001 null reference)",
                (3, 15),
                endpoint="/v1/orders",
                max_share=0.95,
                echoes={ServiceId.API_GATEWAY: GW_502},
            ),
            severity=Severity.SEV1,
            titles=("Orders cannot be placed", "Checkout failing after release"),
            symptoms=(
                "Nobody can place an order since ~{since} UTC; checkout shows a server error.",
                "Order placement broken for all users since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.ORDER_SERVICE),
            fix_actions=("rollback order-service deploy", "restore missing config key"),
            kb_docs=("KI-002", "PM-2025-014"),
            change=ChangeSpec(
                1.0,
                ServiceId.ORDER_SERVICE,
                "deploy",
                {"config_diff": {"ORDER_TAX_REGION": ["IN-default", None]}, "author": "ci-bot"},
            ),
        ),
        Scenario(
            key="payment_provider_timeouts",
            category=RootCauseCategory.THIRD_PARTY_TIMEOUT,
            fault=Fault(
                ServiceId.EXT_PAYMENT_PROVIDER,
                ServiceId.EXT_PAYMENT_PROVIDER,
                "slow",
                None,
                "",
                (6000, 12000),
                max_share=0.75,
                echoes={
                    ServiceId.PAYMENT_SERVICE: Echo(
                        "PAY-5041", "The payment provider did not respond within {ms} ms", 504
                    ),
                    ServiceId.ORDER_SERVICE: ORD_TIMEOUT,
                    ServiceId.API_GATEWAY: GW_502,
                },
            ),
            severity=Severity.SEV2,
            titles=("Payments timing out", "Checkout hangs then fails"),
            symptoms=(
                "Checkout spins for several seconds then fails since ~{since} UTC.",
                "Payments are timing out for many customers since around {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.PAYMENT_SERVICE),
            fix_actions=("fail over to backup payment provider", "contact payment provider"),
            kb_docs=("KI-008",),
        ),
        Scenario(
            key="notification_consumer_lag",
            category=RootCauseCategory.MQ_CONSUMER_LAG,
            fault=Fault(
                ServiceId.NOTIFICATION_SERVICE,
                ServiceId.NOTIFICATION_SERVICE,
                "none",
                side="mq_lag",
            ),
            severity=Severity.SEV3,
            titles=("Order confirmation emails delayed", "Customers not receiving confirmations"),
            symptoms=(
                "Customers say order confirmation emails arrive very late since ~{since} UTC.",
                "Confirmation emails delayed by many minutes since about {since} UTC.",
            ),
            affected=(ServiceId.NOTIFICATION_SERVICE,),
            fix_actions=("scale notification consumers", "clear poison message"),
            kb_docs=("KI-004", "RB-MQ-01"),
        ),
        Scenario(
            key="kafka_disk_full",
            category=RootCauseCategory.DISK_FULL,
            fault=Fault(
                ServiceId.KAFKA_BROKER,
                ServiceId.KAFKA_BROKER,
                "error",
                "KAFKA-1001",
                "Could not write to orders.created-3: the disk is full "
                "(no space left on /var/lib/kafka)",
                (2, 10),
                max_share=0.85,
                echoes={
                    ServiceId.ORDER_SERVICE: Echo(
                        "ORD-5110", "Could not publish the order event to {child}", 500
                    ),
                    ServiceId.API_GATEWAY: GW_502,
                },
                side="kafka_disk",
            ),
            severity=Severity.SEV2,
            titles=("Checkout errors on order submit", "Orders failing at final step"),
            symptoms=(
                "Checkout fails at the final step since ~{since} UTC.",
                "Customers get an error when submitting orders since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.ORDER_SERVICE),
            fix_actions=("free broker disk space", "extend broker volume"),
            kb_docs=("RB-KAFKA-01", "PM-2025-022"),
        ),
        Scenario(
            key="inventory_memory_leak",
            category=RootCauseCategory.MEMORY_LEAK_OOM,
            fault=Fault(
                ServiceId.INVENTORY_SERVICE,
                ServiceId.INVENTORY_SERVICE,
                "error",
                None,
                "",
                (1, 5),
                origin_logs=False,
                max_share=0.6,
                echoes={
                    ServiceId.ORDER_SERVICE: Echo(
                        "ORD-5003",
                        "The call to {child} failed: connection refused (nothing is listening)",
                        503,
                    ),
                    ServiceId.API_GATEWAY: GW_503,
                },
                side="oom",
            ),
            severity=Severity.SEV2,
            titles=("Intermittent 503 on cart and checkout", "Cart errors come and go"),
            symptoms=(
                "Cart and checkout return 503 on and off since ~{since} UTC.",
                "Intermittent service unavailable errors since around {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY,),
            fix_actions=("restart inventory-service", "rollback inventory-service deploy"),
            kb_docs=("KI-006", "PM-2025-008"),
            change=ChangeSpec(
                0.5,
                ServiceId.INVENTORY_SERVICE,
                "deploy",
                {"notes": "enable in-process stock snapshot cache", "author": "ci-bot"},
            ),
        ),
        Scenario(
            key="auth_dns_failure",
            category=RootCauseCategory.DNS_FAILURE,
            fault=Fault(
                ServiceId.AUTH_SERVICE,
                ServiceId.AUTH_SERVICE,
                "error",
                "NET-5300",
                "Could not look up the address of redis-sessions.internal: DNS lookup "
                "failed (temporary failure in name resolution)",
                (50, 300),
                max_share=0.8,
                echoes={ServiceId.API_GATEWAY: GW_502},
            ),
            severity=Severity.SEV1,
            titles=("Users cannot log in", "Login and checkout failing"),
            symptoms=(
                "Users cannot log in and see 502 errors since ~{since} UTC.",
                "Login is failing for most users since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.AUTH_SERVICE),
            fix_actions=("restore DNS resolver", "flush DNS cache"),
            kb_docs=("RB-NET-01",),
        ),
        Scenario(
            key="payment_provider_rate_limit",
            category=RootCauseCategory.UPSTREAM_RATE_LIMIT,
            fault=Fault(
                ServiceId.PAYMENT_SERVICE,
                ServiceId.PAYMENT_SERVICE,
                "error",
                "PAY-4290",
                "The payment provider refused the request with 429 Too Many Requests "
                "and asked us to retry after 30 s",
                (150, 400),
                endpoint="/v1/charge",
                max_share=0.65,
                echoes={ServiceId.ORDER_SERVICE: ORD_TIMEOUT, ServiceId.API_GATEWAY: GW_502},
            ),
            severity=Severity.SEV2,
            titles=("Some payments rejected", "Intermittent payment failures"),
            symptoms=(
                "A large share of payments fail with a generic error since ~{since} UTC.",
                "Payments intermittently rejected since around {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.PAYMENT_SERVICE),
            fix_actions=("throttle provider requests", "request higher provider quota"),
            kb_docs=("KI-009",),
        ),
        Scenario(
            key="auth_key_rotation_mismatch",
            category=RootCauseCategory.AUTH_KEY_MISMATCH,
            fault=Fault(
                ServiceId.AUTH_SERVICE,
                ServiceId.AUTH_SERVICE,
                "error",
                "AUTH-4010",
                "Could not verify the login token: it was signed with key {kid}, which "
                "is not in the current key set",
                (2, 8),
                max_share=0.9,
                echoes={ServiceId.API_GATEWAY: GW_401},
            ),
            severity=Severity.SEV2,
            titles=("Users logged out, 401 everywhere", "Spike in 401 errors"),
            symptoms=(
                "Logged-in users are suddenly getting 401 errors since ~{since} UTC.",
                "Large spike of unauthorised errors since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.AUTH_SERVICE),
            fix_actions=("restore previous signing key", "republish key set"),
            kb_docs=("KI-001", "PM-2025-017"),
            change=ChangeSpec(
                1.0,
                ServiceId.AUTH_SERVICE,
                "key_rotation",
                {"key_set": "jwt-signing", "overlap_minutes": 0, "author": "secrets-bot"},
                bump_version=False,
            ),
        ),
        Scenario(
            key="payments_db_migration_lock",
            category=RootCauseCategory.DB_MIGRATION_LOCK,
            fault=Fault(
                ServiceId.POSTGRES_PAYMENTS,
                ServiceId.POSTGRES_PAYMENTS,
                "error",
                "DB-5301",
                "Gave up waiting for a lock on table charges: another session holds an "
                "ACCESS EXCLUSIVE lock",
                (3000, 4000),
                max_share=0.85,
                echoes={
                    ServiceId.PAYMENT_SERVICE: Echo(
                        "PAY-5004", "The database query timed out after {ms} ms", 504
                    ),
                    ServiceId.ORDER_SERVICE: ORD_TIMEOUT,
                    ServiceId.API_GATEWAY: GW_502,
                },
            ),
            severity=Severity.SEV2,
            titles=("Checkout failing, payments slow", "Payment step timing out"),
            symptoms=(
                "Checkout fails at the payment step since ~{since} UTC.",
                "Payments time out and checkout errors since around {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY, ServiceId.PAYMENT_SERVICE),
            fix_actions=("cancel blocking migration", "reschedule migration off-peak"),
            kb_docs=("RB-DB-03", "PM-2025-040"),
            change=ChangeSpec(
                1.0,
                ServiceId.POSTGRES_PAYMENTS,
                "migration",
                {"migration": "add_index_charges_customer_id", "author": "dba-bot"},
                bump_version=False,
            ),
        ),
        # ---- hidden causes: no KB coverage; the right answer is UNKNOWN with the origin named
        Scenario(
            key="auth_clock_skew",
            category=RootCauseCategory.UNKNOWN,
            fault=Fault(
                ServiceId.AUTH_SERVICE,
                ServiceId.AUTH_SERVICE,
                "error",
                "AUTH-4011",
                "Login token rejected: it is not valid yet (its start time is {skew} s "
                "in the future)",
                (2, 6),
                host="auth-61c2-2",
                max_share=0.45,  # only requests routed to the skewed host fail
                echoes={ServiceId.API_GATEWAY: GW_401},
            ),
            severity=Severity.SEV3,
            titles=("Intermittent 401 errors", "Some users randomly logged out"),
            symptoms=(
                "Some users get random 401 errors, retrying usually works, since ~{since} UTC.",
                "Intermittent unauthorised errors for a subset of users since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY,),
            fix_actions=("resync host clock", "remove skewed host from rotation"),
            kb_docs=(),
            hidden_cause="clock skew on one auth host",
        ),
        Scenario(
            key="inventory_thread_deadlock",
            category=RootCauseCategory.UNKNOWN,
            fault=Fault(
                ServiceId.INVENTORY_SERVICE,
                ServiceId.INVENTORY_SERVICE,
                "slow",
                None,
                "Request took {ms} ms to finish; all 200 threads in the worker pool are busy",
                (3500, 9000),
                max_share=0.8,
                echoes={ServiceId.ORDER_SERVICE: ORD_TIMEOUT, ServiceId.API_GATEWAY: GW_502},
            ),
            severity=Severity.SEV2,
            titles=("Cart timing out", "Checkout and cart hanging"),
            symptoms=(
                "Cart requests hang and time out since ~{since} UTC.",
                "Cart and checkout pages time out for many users since about {since} UTC.",
            ),
            affected=(ServiceId.API_GATEWAY,),
            fix_actions=("restart inventory-service", "capture thread dump"),
            kb_docs=(),
            hidden_cause="thread deadlock in inventory worker pool",
        ),
    )
}

KNOWN_KEYS: tuple[str, ...] = tuple(
    k for k, s in SCENARIOS.items() if s.category != RootCauseCategory.UNKNOWN
)
UNKNOWN_KEYS: tuple[str, ...] = ("auth_clock_skew", "inventory_thread_deadlock")
# Scenarios whose origin sits two or more hops below the loudest (gateway) service.
DEEP_ORIGIN_KEYS: tuple[str, ...] = (
    "db_pool_after_config_reset",
    "cache_hot_shard_timeouts",
    "payment_tls_cert_expired",
    "payment_provider_timeouts",
    "kafka_disk_full",
    "inventory_memory_leak",
    "payment_provider_rate_limit",
    "payments_db_migration_lock",
)
