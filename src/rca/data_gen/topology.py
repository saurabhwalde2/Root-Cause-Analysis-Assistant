"""The simulated system: hosts, normal latencies, and the call tree of each request type."""

from dataclasses import dataclass, field

from rca.taxonomy import SERVICES, ServiceId

S = ServiceId


@dataclass(frozen=True)
class Call:
    """One span in a request: a service, the endpoint it serves, and its downstream calls."""

    service: ServiceId
    endpoint: str
    children: tuple["Call", ...] = field(default_factory=tuple)

    def contains(self, service: ServiceId) -> bool:
        return self.service == service or any(c.contains(service) for c in self.children)


# Fixed host names (no randomness here, so they never change between runs).
HOSTS: dict[ServiceId, tuple[str, ...]] = {
    S.API_GATEWAY: ("gw-5d8b-1", "gw-5d8b-2", "gw-5d8b-3"),
    S.AUTH_SERVICE: ("auth-61c2-1", "auth-61c2-2"),
    S.ORDER_SERVICE: ("order-9e47-1", "order-9e47-2", "order-9e47-3"),
    S.PAYMENT_SERVICE: ("payment-7c9f-1", "payment-7c9f-2"),
    S.INVENTORY_SERVICE: ("inventory-3a10-1", "inventory-3a10-2"),
    S.NOTIFICATION_SERVICE: ("notif-b2e5-1",),
    S.REDIS_CACHE: ("redis-0", "redis-1"),
    S.POSTGRES_PAYMENTS: ("pg-payments-0",),
    S.KAFKA_BROKER: ("kafka-0", "kafka-1", "kafka-2"),
}

# Normal per-span latency (mean ms, spread ms) for the service's own work.
BASE_LATENCY_MS: dict[ServiceId, tuple[int, int]] = {
    S.API_GATEWAY: (6, 3),
    S.AUTH_SERVICE: (14, 6),
    S.ORDER_SERVICE: (35, 12),
    S.PAYMENT_SERVICE: (55, 20),
    S.INVENTORY_SERVICE: (22, 8),
    S.NOTIFICATION_SERVICE: (40, 15),
    S.REDIS_CACHE: (2, 1),
    S.POSTGRES_PAYMENTS: (9, 4),
    S.KAFKA_BROKER: (4, 2),
    S.EXT_PAYMENT_PROVIDER: (180, 60),
}

# How long a caller waits on a downstream call before giving up.
CALL_TIMEOUT_MS: dict[ServiceId, int] = {
    S.API_GATEWAY: 10_000,
    S.AUTH_SERVICE: 500,
    S.ORDER_SERVICE: 3_000,
    S.PAYMENT_SERVICE: 5_000,
    S.INVENTORY_SERVICE: 500,
}

_redis_auth = Call(S.REDIS_CACHE, "GET session")
_redis_inv = Call(S.REDIS_CACHE, "GET stock")
_auth = Call(S.AUTH_SERVICE, "/v1/token/verify", (_redis_auth,))
_inventory = Call(S.INVENTORY_SERVICE, "/v1/stock/reserve", (_redis_inv,))
_payment = Call(
    S.PAYMENT_SERVICE,
    "/v1/charge",
    (Call(S.POSTGRES_PAYMENTS, "INSERT charges"), Call(S.EXT_PAYMENT_PROVIDER, "POST /authorize")),
)
_publish = Call(S.KAFKA_BROKER, "produce orders.created")

REQUEST_TYPES: dict[str, tuple[float, Call]] = {
    "checkout": (
        0.35,
        Call(
            S.API_GATEWAY,
            "POST /checkout",
            (_auth, Call(S.ORDER_SERVICE, "/v1/orders", (_inventory, _payment, _publish))),
        ),
    ),
    "browse": (
        0.45,
        Call(
            S.API_GATEWAY,
            "GET /cart",
            (_auth, Call(S.ORDER_SERVICE, "/v1/cart", (_inventory,))),
        ),
    ),
    "login": (0.20, Call(S.API_GATEWAY, "POST /login", (_auth,))),
}


def emits_logs(service: ServiceId) -> bool:
    return SERVICES[service].emits_logs
