"""Fixed vocabularies shared by every layer: categories, services, error codes.

Contracts layer: imports only the standard library.
"""

from dataclasses import dataclass
from enum import StrEnum


class RootCauseCategory(StrEnum):
    DB_POOL_EXHAUSTION = "DB_POOL_EXHAUSTION"
    CACHE_TIMEOUT = "CACHE_TIMEOUT"
    TLS_CERT_EXPIRED = "TLS_CERT_EXPIRED"
    BAD_CONFIG_DEPLOY = "BAD_CONFIG_DEPLOY"
    THIRD_PARTY_TIMEOUT = "THIRD_PARTY_TIMEOUT"
    MQ_CONSUMER_LAG = "MQ_CONSUMER_LAG"
    DISK_FULL = "DISK_FULL"
    MEMORY_LEAK_OOM = "MEMORY_LEAK_OOM"
    DNS_FAILURE = "DNS_FAILURE"
    UPSTREAM_RATE_LIMIT = "UPSTREAM_RATE_LIMIT"
    AUTH_KEY_MISMATCH = "AUTH_KEY_MISMATCH"
    DB_MIGRATION_LOCK = "DB_MIGRATION_LOCK"
    UNKNOWN = "UNKNOWN"


class ServiceId(StrEnum):
    API_GATEWAY = "api-gateway"
    AUTH_SERVICE = "auth-service"
    ORDER_SERVICE = "order-service"
    PAYMENT_SERVICE = "payment-service"
    INVENTORY_SERVICE = "inventory-service"
    NOTIFICATION_SERVICE = "notification-service"
    REDIS_CACHE = "redis-cache"
    POSTGRES_PAYMENTS = "postgres-payments"
    KAFKA_BROKER = "kafka-broker"
    EXT_PAYMENT_PROVIDER = "ext-payment-provider"


class Severity(StrEnum):
    SEV1 = "SEV1"
    SEV2 = "SEV2"
    SEV3 = "SEV3"
    SEV4 = "SEV4"


class Difficulty(StrEnum):
    KNOWN = "known"
    NOISY = "noisy"
    CASCADING = "cascading"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ServiceInfo:
    service_id: ServiceId
    tier: str  # edge | core | data | external
    owner_team: str
    depends_on: tuple[ServiceId, ...]
    emits_logs: bool = True


S = ServiceId

SERVICES: dict[ServiceId, ServiceInfo] = {
    s.service_id: s
    for s in (
        ServiceInfo(S.API_GATEWAY, "edge", "team-edge", (S.AUTH_SERVICE, S.ORDER_SERVICE)),
        ServiceInfo(S.AUTH_SERVICE, "core", "team-identity", (S.REDIS_CACHE,)),
        ServiceInfo(
            S.ORDER_SERVICE,
            "core",
            "team-orders",
            (S.PAYMENT_SERVICE, S.INVENTORY_SERVICE, S.KAFKA_BROKER),
        ),
        ServiceInfo(
            S.PAYMENT_SERVICE,
            "core",
            "team-payments",
            (S.POSTGRES_PAYMENTS, S.EXT_PAYMENT_PROVIDER),
        ),
        ServiceInfo(S.INVENTORY_SERVICE, "core", "team-inventory", (S.REDIS_CACHE,)),
        ServiceInfo(S.NOTIFICATION_SERVICE, "core", "team-notifications", (S.KAFKA_BROKER,)),
        ServiceInfo(S.REDIS_CACHE, "data", "team-platform", ()),
        ServiceInfo(S.POSTGRES_PAYMENTS, "data", "team-dba", ()),
        ServiceInfo(S.KAFKA_BROKER, "data", "team-platform", ()),
        ServiceInfo(S.EXT_PAYMENT_PROVIDER, "external", "vendor-payments", (), emits_logs=False),
    )
}


@dataclass(frozen=True)
class ErrorCode:
    code: str
    service: ServiceId
    meaning: str
    points_to: ServiceId | None = None  # the dependency this error blames, if any
    benign: bool = False  # normal background noise (client errors, slow-query warnings)


ERROR_CODES: dict[str, ErrorCode] = {
    e.code: e
    for e in (
        ErrorCode("GW-4290", S.API_GATEWAY, "client rate limited (HTTP 429)", benign=True),
        ErrorCode("AUTH-4012", S.AUTH_SERVICE, "invalid credentials", benign=True),
        ErrorCode("ORD-4040", S.ORDER_SERVICE, "order not found", benign=True),
        ErrorCode("PAY-5004", S.PAYMENT_SERVICE, "database query timed out", S.POSTGRES_PAYMENTS),
        ErrorCode("REDIS-2001", S.REDIS_CACHE, "slow command (warning)"),
        ErrorCode("GW-5020", S.API_GATEWAY, "upstream returned an error (HTTP 502)"),
        ErrorCode("GW-5030", S.API_GATEWAY, "upstream unavailable (HTTP 503)"),
        ErrorCode("GW-4011", S.API_GATEWAY, "request rejected as unauthorised (HTTP 401)"),
        ErrorCode("AUTH-4010", S.AUTH_SERVICE, "token signature verification failed"),
        ErrorCode("AUTH-4011", S.AUTH_SERVICE, "token not yet valid"),
        ErrorCode("NET-5300", S.AUTH_SERVICE, "hostname resolution failed"),
        ErrorCode("ORD-5001", S.ORDER_SERVICE, "unhandled null reference while building order"),
        ErrorCode("ORD-5003", S.ORDER_SERVICE, "upstream call timed out"),
        ErrorCode("ORD-5110", S.ORDER_SERVICE, "failed to publish order event"),
        ErrorCode("CFG-4001", S.ORDER_SERVICE, "required configuration key missing"),
        ErrorCode("PAY-4012", S.PAYMENT_SERVICE, "timed out acquiring a database connection"),
        ErrorCode("PAY-4290", S.PAYMENT_SERVICE, "payment provider returned HTTP 429"),
        ErrorCode(
            "PAY-5041", S.PAYMENT_SERVICE, "payment provider call timed out", S.EXT_PAYMENT_PROVIDER
        ),
        ErrorCode("TLS-4950", S.PAYMENT_SERVICE, "TLS handshake with peer failed"),
        ErrorCode("INV-5031", S.INVENTORY_SERVICE, "cache read timed out"),
        ErrorCode("SYS-1370", S.INVENTORY_SERVICE, "container killed: out of memory"),
        ErrorCode("NOTIF-4301", S.NOTIFICATION_SERVICE, "consumer lag above threshold"),
        ErrorCode("KAFKA-1001", S.KAFKA_BROKER, "no space left on log directory"),
        ErrorCode("DB-5301", S.POSTGRES_PAYMENTS, "lock wait timeout exceeded"),
        ErrorCode("DB-2001", S.POSTGRES_PAYMENTS, "slow query (warning)", benign=True),
    )
}


def dependency_depth(service: ServiceId) -> int:
    """Return how many hops `service` sits below the edge (api-gateway = 0)."""
    depth = {S.API_GATEWAY: 0}
    frontier = [S.API_GATEWAY]
    while frontier:
        nxt: list[ServiceId] = []
        for parent in frontier:
            for child in SERVICES[parent].depends_on:
                if child not in depth:
                    depth[child] = depth[parent] + 1
                    nxt.append(child)
        frontier = nxt
    # notification-service hangs off kafka-broker as a consumer, not under the gateway
    return depth.get(service, depth[S.KAFKA_BROKER] + 1)
