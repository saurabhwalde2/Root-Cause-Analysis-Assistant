"""Fixed vocabularies shared by every layer: categories, services and error codes.

This module belongs to the contracts layer, so it imports nothing but the standard library.
"""

from dataclasses import dataclass
from enum import StrEnum


class RootCauseCategory(StrEnum):
    """The root-cause categories a report may name (UNKNOWN when none fits)."""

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


# The services of the simulated system, external provider included. A comment, not a docstring:
# the enum's docstring would go into the query_logs tool schema the model is shown.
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
    """Incident severity, SEV1 the worst."""

    SEV1 = "SEV1"
    SEV2 = "SEV2"
    SEV3 = "SEV3"
    SEV4 = "SEV4"


class Difficulty(StrEnum):
    """How an evaluation incident was built."""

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
    """A service's tier, owning team and direct dependencies."""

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


def dependencies_of(service: ServiceId) -> set[ServiceId]:
    """Every service `service` depends on, directly or through others."""
    found: set[ServiceId] = set()
    to_visit = list(SERVICES[service].depends_on)
    while to_visit:
        dependency = to_visit.pop()
        if dependency not in found:
            found.add(dependency)
            to_visit.extend(SERVICES[dependency].depends_on)
    return found


def callers_of(service: ServiceId) -> set[ServiceId]:
    """Every service that depends on `service`, directly or through others (its blast radius)."""
    callers: set[ServiceId] = set()
    frontier = [service]
    while frontier:
        target = frontier.pop()
        for info in _SERVICE_LIST:
            if target in info.depends_on and info.service_id not in callers:
                callers.add(info.service_id)
                frontier.append(info.service_id)
    return callers


# --------------------------------------------------------------------------- error codes
@dataclass(frozen=True)
class ErrorCode:
    """An error code: who logs it, what it means, and what it blames."""

    code: str
    service: ServiceId
    meaning: str
    points_to: ServiceId | None = None  # the dependency this error blames, if any
    benign: bool = False  # normal background noise (client errors, slow-query warnings)


_ERROR_CODE_LIST = (
    # api-gateway
    ErrorCode(
        "GW-5020",
        ServiceId.API_GATEWAY,
        "a service behind the gateway returned an error (HTTP 502)",
    ),
    ErrorCode(
        "GW-5030", ServiceId.API_GATEWAY, "a service behind the gateway is not available (HTTP 503)"
    ),
    ErrorCode(
        "GW-4011",
        ServiceId.API_GATEWAY,
        "request refused because the login was not accepted (HTTP 401)",
    ),
    ErrorCode(
        "GW-4290", ServiceId.API_GATEWAY, "a client sent too many requests (HTTP 429)", benign=True
    ),
    # auth-service
    ErrorCode("AUTH-4010", ServiceId.AUTH_SERVICE, "login token signature could not be verified"),
    ErrorCode("AUTH-4011", ServiceId.AUTH_SERVICE, "login token is not valid yet"),
    ErrorCode("AUTH-4012", ServiceId.AUTH_SERVICE, "wrong username or password", benign=True),
    ErrorCode("NET-5300", ServiceId.AUTH_SERVICE, "DNS lookup of a host name failed"),
    # order-service
    ErrorCode(
        "ORD-5001", ServiceId.ORDER_SERVICE, "order could not be built because a value was empty"
    ),
    ErrorCode("ORD-5003", ServiceId.ORDER_SERVICE, "a call to another service timed out"),
    ErrorCode("ORD-5110", ServiceId.ORDER_SERVICE, "order event could not be published"),
    ErrorCode("ORD-4040", ServiceId.ORDER_SERVICE, "order not found", benign=True),
    ErrorCode("CFG-4001", ServiceId.ORDER_SERVICE, "a required configuration key is missing"),
    # payment-service
    ErrorCode("PAY-4012", ServiceId.PAYMENT_SERVICE, "no free database connection in time"),
    ErrorCode(
        "PAY-4290", ServiceId.PAYMENT_SERVICE, "payment provider refused the request (HTTP 429)"
    ),
    ErrorCode(
        "PAY-5004",
        ServiceId.PAYMENT_SERVICE,
        "database query timed out",
        points_to=ServiceId.POSTGRES_PAYMENTS,
    ),
    ErrorCode(
        "PAY-5041",
        ServiceId.PAYMENT_SERVICE,
        "payment provider did not respond in time",
        points_to=ServiceId.EXT_PAYMENT_PROVIDER,
    ),
    ErrorCode("TLS-4950", ServiceId.PAYMENT_SERVICE, "secure (TLS) connection could not be set up"),
    # inventory, notifications and data services
    ErrorCode("INV-5031", ServiceId.INVENTORY_SERVICE, "reading from the cache timed out"),
    ErrorCode(
        "SYS-1370", ServiceId.INVENTORY_SERVICE, "container killed because it ran out of memory"
    ),
    ErrorCode(
        "NOTIF-4301", ServiceId.NOTIFICATION_SERVICE, "message consumer has fallen too far behind"
    ),
    ErrorCode("KAFKA-1001", ServiceId.KAFKA_BROKER, "broker disk is full"),
    ErrorCode("REDIS-2001", ServiceId.REDIS_CACHE, "cache command was slow (warning)"),
    ErrorCode("DB-5301", ServiceId.POSTGRES_PAYMENTS, "query gave up waiting for a table lock"),
    ErrorCode(
        "DB-2001", ServiceId.POSTGRES_PAYMENTS, "database query was slow (warning)", benign=True
    ),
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
