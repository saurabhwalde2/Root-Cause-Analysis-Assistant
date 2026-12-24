"""The simulated shop: hosts, normal latencies, and the call tree of each request type.

`Topology` bundles them so the log simulator can run another system the same way (the internal
IT services live in it_topology.py).
"""

from dataclasses import dataclass, field

from rca.taxonomy import SERVICES, ServiceId


@dataclass(frozen=True)
class Call:
    """One span in a request: a service, the endpoint it serves, and its downstream calls."""

    service: ServiceId
    endpoint: str
    children: tuple["Call", ...] = field(default_factory=tuple)

    def contains(self, service: ServiceId) -> bool:
        """True if `service` appears anywhere in this call tree."""
        return self.service == service or any(child.contains(service) for child in self.children)


# Fixed host names (no randomness here, so they never change between runs).
HOSTS: dict[ServiceId, tuple[str, ...]] = {
    ServiceId.API_GATEWAY: ("gw-5d8b-1", "gw-5d8b-2", "gw-5d8b-3"),
    ServiceId.AUTH_SERVICE: ("auth-61c2-1", "auth-61c2-2"),
    ServiceId.ORDER_SERVICE: ("order-9e47-1", "order-9e47-2", "order-9e47-3"),
    ServiceId.PAYMENT_SERVICE: ("payment-7c9f-1", "payment-7c9f-2"),
    ServiceId.INVENTORY_SERVICE: ("inventory-3a10-1", "inventory-3a10-2"),
    ServiceId.NOTIFICATION_SERVICE: ("notif-b2e5-1",),
    ServiceId.REDIS_CACHE: ("redis-0", "redis-1"),
    ServiceId.POSTGRES_PAYMENTS: ("pg-payments-0",),
    ServiceId.KAFKA_BROKER: ("kafka-0", "kafka-1", "kafka-2"),
}

# Normal per-span latency (mean ms, spread ms) for the service's own work.
BASE_LATENCY_MS: dict[ServiceId, tuple[int, int]] = {
    ServiceId.API_GATEWAY: (6, 3),
    ServiceId.AUTH_SERVICE: (14, 6),
    ServiceId.ORDER_SERVICE: (35, 12),
    ServiceId.PAYMENT_SERVICE: (55, 20),
    ServiceId.INVENTORY_SERVICE: (22, 8),
    ServiceId.NOTIFICATION_SERVICE: (40, 15),
    ServiceId.REDIS_CACHE: (2, 1),
    ServiceId.POSTGRES_PAYMENTS: (9, 4),
    ServiceId.KAFKA_BROKER: (4, 2),
    ServiceId.EXT_PAYMENT_PROVIDER: (180, 60),
}

# How long a caller waits on a downstream call before giving up.
CALL_TIMEOUT_MS: dict[ServiceId, int] = {
    ServiceId.API_GATEWAY: 10_000,
    ServiceId.AUTH_SERVICE: 500,
    ServiceId.ORDER_SERVICE: 3_000,
    ServiceId.PAYMENT_SERVICE: 5_000,
    ServiceId.INVENTORY_SERVICE: 500,
}

# Building blocks of the request call trees below.
_session_lookup = Call(ServiceId.REDIS_CACHE, "GET session")
_stock_lookup = Call(ServiceId.REDIS_CACHE, "GET stock")
_token_check = Call(ServiceId.AUTH_SERVICE, "/v1/token/verify", (_session_lookup,))
_stock_reservation = Call(ServiceId.INVENTORY_SERVICE, "/v1/stock/reserve", (_stock_lookup,))
_charge_card = Call(
    ServiceId.PAYMENT_SERVICE,
    "/v1/charge",
    (
        Call(ServiceId.POSTGRES_PAYMENTS, "INSERT charges"),
        Call(ServiceId.EXT_PAYMENT_PROVIDER, "POST /authorize"),
    ),
)
_publish_order_event = Call(ServiceId.KAFKA_BROKER, "produce orders.created")

REQUEST_TYPES: dict[str, tuple[float, Call]] = {
    "checkout": (
        0.35,
        Call(
            ServiceId.API_GATEWAY,
            "POST /checkout",
            (
                _token_check,
                Call(
                    ServiceId.ORDER_SERVICE,
                    "/v1/orders",
                    (_stock_reservation, _charge_card, _publish_order_event),
                ),
            ),
        ),
    ),
    "browse": (
        0.45,
        Call(
            ServiceId.API_GATEWAY,
            "GET /cart",
            (_token_check, Call(ServiceId.ORDER_SERVICE, "/v1/cart", (_stock_reservation,))),
        ),
    ),
    "login": (0.20, Call(ServiceId.API_GATEWAY, "POST /login", (_token_check,))),
}


@dataclass(frozen=True)
class Topology:
    """One simulated system: its hosts, latencies, caller timeouts and request types."""

    hosts: dict[ServiceId, tuple[str, ...]]
    base_latency_ms: dict[ServiceId, tuple[int, int]]
    call_timeout_ms: dict[ServiceId, int]
    request_types: dict[str, tuple[float, Call]]
    traffic_scale: float = 1.0  # multiplies the shop's request rate (about 5 a minute)


SHOP_TOPOLOGY = Topology(HOSTS, BASE_LATENCY_MS, CALL_TIMEOUT_MS, REQUEST_TYPES)


def emits_logs(service: ServiceId) -> bool:
    """External services (the payment provider) leave no logs of their own."""
    return SERVICES[service].emits_logs
