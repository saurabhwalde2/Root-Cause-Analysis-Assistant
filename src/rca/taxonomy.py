"""Fixed vocabularies shared by every layer: categories, services and error codes.

This module belongs to the contracts layer, so it imports nothing but the standard library.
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


def parse_service(value: str | None) -> ServiceId | None:
    """Return the ServiceId for `value`, or None if it is not one of our services."""
    if value is None:
        return None
    try:
        return ServiceId(value.strip().lower())
    except ValueError:
        return None


def parse_category(value: str | None) -> RootCauseCategory:
    """Return the category for `value` (case-insensitive), or UNKNOWN if it is not one."""
    try:
        return RootCauseCategory((value or "").strip().upper())
    except ValueError:
        return RootCauseCategory.UNKNOWN


# --------------------------------------------------------------------------- services
@dataclass(frozen=True)
class ServiceInfo:
    service_id: ServiceId
    tier: str  # edge | core | data | external
    owner_team: str
    depends_on: tuple[ServiceId, ...]
    emits_logs: bool = True


_SERVICE_LIST = (
    ServiceInfo(
        ServiceId.API_GATEWAY,
        "edge",
        "team-edge",
        (ServiceId.AUTH_SERVICE, ServiceId.ORDER_SERVICE),
    ),
    ServiceInfo(ServiceId.AUTH_SERVICE, "core", "team-identity", (ServiceId.REDIS_CACHE,)),
    ServiceInfo(
        ServiceId.ORDER_SERVICE,
        "core",
        "team-orders",
        (ServiceId.PAYMENT_SERVICE, ServiceId.INVENTORY_SERVICE, ServiceId.KAFKA_BROKER),
    ),
    ServiceInfo(
        ServiceId.PAYMENT_SERVICE,
        "core",
        "team-payments",
        (ServiceId.POSTGRES_PAYMENTS, ServiceId.EXT_PAYMENT_PROVIDER),
    ),
    ServiceInfo(ServiceId.INVENTORY_SERVICE, "core", "team-inventory", (ServiceId.REDIS_CACHE,)),
    ServiceInfo(
        ServiceId.NOTIFICATION_SERVICE, "core", "team-notifications", (ServiceId.KAFKA_BROKER,)
    ),
    ServiceInfo(ServiceId.REDIS_CACHE, "data", "team-platform", ()),
    ServiceInfo(ServiceId.POSTGRES_PAYMENTS, "data", "team-dba", ()),
    ServiceInfo(ServiceId.KAFKA_BROKER, "data", "team-platform", ()),
    ServiceInfo(
        ServiceId.EXT_PAYMENT_PROVIDER, "external", "vendor-payments", (), emits_logs=False
    ),
)

SERVICES: dict[ServiceId, ServiceInfo] = {info.service_id: info for info in _SERVICE_LIST}


def _compute_depths() -> dict[ServiceId, int]:
    """Hops below the edge for every service (api-gateway = 0), by breadth-first search."""
    depths = {ServiceId.API_GATEWAY: 0}
    frontier = [ServiceId.API_GATEWAY]
    while frontier:
        next_frontier = []
        for parent in frontier:
            for child in SERVICES[parent].depends_on:
                if child not in depths:
                    depths[child] = depths[parent] + 1
                    next_frontier.append(child)
        frontier = next_frontier
    # notification-service consumes from kafka-broker; it is not called through the gateway
    depths[ServiceId.NOTIFICATION_SERVICE] = depths[ServiceId.KAFKA_BROKER] + 1
    return depths


_DEPTHS = _compute_depths()


def dependency_depth(service: ServiceId) -> int:
    """How many hops `service` sits below the edge (api-gateway = 0)."""
    return _DEPTHS[service]


# --------------------------------------------------------------------------- error codes
@dataclass(frozen=True)
class ErrorCode:
    code: str
    service: ServiceId
    meaning: str
    points_to: ServiceId | None = None  # the dependency this error blames, if any
    benign: bool = False  # normal background noise (client errors, slow-query warnings)


_ERROR_CODE_LIST = (
    # api-gateway
    ErrorCode("GW-5020", ServiceId.API_GATEWAY, "upstream returned an error (HTTP 502)"),
    ErrorCode("GW-5030", ServiceId.API_GATEWAY, "upstream unavailable (HTTP 503)"),
    ErrorCode("GW-4011", ServiceId.API_GATEWAY, "request rejected as unauthorised (HTTP 401)"),
    ErrorCode("GW-4290", ServiceId.API_GATEWAY, "client rate limited (HTTP 429)", benign=True),
    # auth-service
    ErrorCode("AUTH-4010", ServiceId.AUTH_SERVICE, "token signature verification failed"),
    ErrorCode("AUTH-4011", ServiceId.AUTH_SERVICE, "token not yet valid"),
    ErrorCode("AUTH-4012", ServiceId.AUTH_SERVICE, "invalid credentials", benign=True),
    ErrorCode("NET-5300", ServiceId.AUTH_SERVICE, "hostname resolution failed"),
    # order-service
    ErrorCode("ORD-5001", ServiceId.ORDER_SERVICE, "unhandled null reference building an order"),
    ErrorCode("ORD-5003", ServiceId.ORDER_SERVICE, "upstream call timed out"),
    ErrorCode("ORD-5110", ServiceId.ORDER_SERVICE, "failed to publish order event"),
    ErrorCode("ORD-4040", ServiceId.ORDER_SERVICE, "order not found", benign=True),
    ErrorCode("CFG-4001", ServiceId.ORDER_SERVICE, "required configuration key missing"),
    # payment-service
    ErrorCode("PAY-4012", ServiceId.PAYMENT_SERVICE, "timed out acquiring a DB connection"),
    ErrorCode("PAY-4290", ServiceId.PAYMENT_SERVICE, "payment provider returned HTTP 429"),
    ErrorCode(
        "PAY-5004",
        ServiceId.PAYMENT_SERVICE,
        "database query timed out",
        points_to=ServiceId.POSTGRES_PAYMENTS,
    ),
    ErrorCode(
        "PAY-5041",
        ServiceId.PAYMENT_SERVICE,
        "payment provider call timed out",
        points_to=ServiceId.EXT_PAYMENT_PROVIDER,
    ),
    ErrorCode("TLS-4950", ServiceId.PAYMENT_SERVICE, "TLS handshake with peer failed"),
    # inventory, notifications and data services
    ErrorCode("INV-5031", ServiceId.INVENTORY_SERVICE, "cache read timed out"),
    ErrorCode("SYS-1370", ServiceId.INVENTORY_SERVICE, "container killed: out of memory"),
    ErrorCode("NOTIF-4301", ServiceId.NOTIFICATION_SERVICE, "consumer lag above threshold"),
    ErrorCode("KAFKA-1001", ServiceId.KAFKA_BROKER, "no space left on log directory"),
    ErrorCode("REDIS-2001", ServiceId.REDIS_CACHE, "slow command (warning)"),
    ErrorCode("DB-5301", ServiceId.POSTGRES_PAYMENTS, "lock wait timeout exceeded"),
    ErrorCode("DB-2001", ServiceId.POSTGRES_PAYMENTS, "slow query (warning)", benign=True),
)

ERROR_CODES: dict[str, ErrorCode] = {entry.code: entry for entry in _ERROR_CODE_LIST}


def is_benign(code: str | None) -> bool:
    """True for codes that are normal background noise rather than a sign of failure."""
    return code is not None and code in ERROR_CODES and ERROR_CODES[code].benign


def blamed_dependency(code: str | None) -> ServiceId | None:
    """The dependency an error code blames (e.g. PAY-5041 -> ext-payment-provider), if any."""
    if code is None or code not in ERROR_CODES:
        return None
    return ERROR_CODES[code].points_to
