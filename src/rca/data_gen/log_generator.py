"""Trace-based log simulation: baseline traffic plus fault injection.

Every request is simulated as a trace that walks its call tree (see topology.py). A fault makes
one span fail or hang; each caller then logs its own error once the failure reaches it, either a
few milliseconds later or when its timeout expires. That is what makes the gateway the loudest
service without being the cause.

Times are integer milliseconds from the simulation start and become UTC timestamps only when
the events are finalised. Every random choice comes from the `random.Random` passed in, and the
order of those choices is part of the output: changing it changes the dataset.
"""

import bisect
import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from rca.data_gen.scenarios import Echo, Fault
from rca.data_gen.topology import HOSTS, SHOP_TOPOLOGY, Call, Topology, emits_logs
from rca.taxonomy import SERVICES, ServiceId

MINUTE_MS = 60_000
DEFAULT_ECHO = Echo(None, "The call to {child} failed", 502)


@dataclass
class ActiveFault:
    """A fault scheduled at a point in simulated time."""

    fault: Fault
    onset_ms: int
    end_ms: int
    ramp_ms: int
    tag: str
    pool_size: int = 10  # values used in message templates
    key_id: str = "k-2026-11"

    def share(self, at_ms: int) -> float:
        """Share of eligible requests that fail at `at_ms`: 20 % at onset, ramping to the max."""
        if at_ms < self.onset_ms or at_ms > self.end_ms:
            return 0.0
        progress = min(1.0, (at_ms - self.onset_ms) / self.ramp_ms)
        return 0.2 + (self.fault.max_share - 0.2) * progress


@dataclass
class Window:
    """An incident window: every line inside it gets the window's opaque tag."""

    start_ms: int
    end_ms: int
    tag: str
    faults: list[ActiveFault] = field(default_factory=list)
    noise_factor: float = 1.0


@dataclass
class SpanResult:
    """How one simulated span ended."""

    end_ms: int
    failed: bool
    latency_ms: int
    error_code: str | None = None  # the code this span logged when it failed
    http_status: int | None = None


class Simulator:
    """Generates log events into `self.events` (raw dicts, times in simulation milliseconds)."""

    def __init__(
        self,
        rng: random.Random,
        start: datetime,
        version_timelines: dict[ServiceId, list[tuple[int, str]]],
        topology: Topology = SHOP_TOPOLOGY,
        noise: "Callable[[Simulator, int], None] | None" = None,
    ) -> None:
        """Seeded random stream, start time, each service's version timeline, the simulated
        system (the shop unless given) and its everyday noise (the shop's unless given)."""
        self.rng = rng
        self.start = start
        self.events: list[dict] = []
        self.topology = topology
        self._noise = noise
        self._version_timelines = version_timelines
        hosts = topology.hosts
        self._host_skew_ms = {
            host: rng.randint(-30, 30) for service in hosts for host in hosts[service]
        }

    # ------------------------------------------------------------------ small helpers
    def new_id(self, prefix: str, hex_digits: int) -> str:
        """A random ID such as `c-8f3a1d0c2b7e`, from the seeded stream."""
        return f"{prefix}-{self.rng.getrandbits(hex_digits * 4):0{hex_digits}x}"

    def _version_at(self, service: ServiceId, at_ms: int) -> str | None:
        """The service's deployed version at `at_ms`, or None if never set."""
        timeline = self._version_timelines.get(service)
        if not timeline:
            return None
        index = bisect.bisect_right([changed_ms for changed_ms, _ in timeline], at_ms) - 1
        return timeline[max(index, 0)][1]

    def _own_latency(self, service: ServiceId) -> int:
        """Time a span spends in its own service, from that service's profile."""
        mean, spread = self.topology.base_latency_ms[service]
        return max(1, int(self.rng.gauss(mean, spread)))

    def emit(
        self,
        at_ms: int,
        service: ServiceId,
        level: str,
        message: str,
        *,
        host: str | None = None,
        code: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        status: int | None = None,
        latency_ms: int | None = None,
        attrs: dict | None = None,
    ) -> None:
        """Record one log line. Services that cannot log (external) are skipped."""
        if not emits_logs(service):
            return
        host = host or self.rng.choice(self.topology.hosts[service])
        attributes = dict(attrs or {})
        version = self._version_at(service, at_ms)
        if version:
            attributes["version"] = version
        self.events.append(
            {
                "t": at_ms + self._host_skew_ms.get(host, 0),
                "service": service.value,
                "host": host,
                "level": level,
                "error_code": code,
                "message": message,
                "correlation_id": trace_id,
                "span_id": span_id,
                "http_status": status,
                "latency_ms": latency_ms,
                "attrs": attributes,
            }
        )

    # ------------------------------------------------------------------ one request
    def simulate_request(self, start_ms: int, root: Call, faults: list[ActiveFault]) -> None:
        """Simulate one user request (a trace) through its call tree."""
        trace_id = self.new_id("c", 12)
        active = self._fault_for_trace(start_ms, root, faults)
        result = self._simulate_span(root, start_ms, trace_id, active)

        if result.failed and SERVICES[root.service].tier == "edge":
            self._client_retries(result, root, trace_id)
        elif not result.failed and root.endpoint == "POST /checkout":
            self._consume_order_event(result.end_ms, trace_id)

    def _fault_for_trace(
        self, start_ms: int, root: Call, faults: list[ActiveFault]
    ) -> ActiveFault | None:
        """Decide once per trace which fault (if any) hits it."""
        for active in faults:
            if root.contains(active.fault.fail_at) and self.rng.random() < active.share(start_ms):
                return active
        return None

    def _client_retries(self, result: SpanResult, root: Call, trace_id: str) -> None:
        """Clients retry failed requests, so the edge service logs the same failure again."""
        retry_at = result.end_ms
        for _ in range(self.rng.choice((0, 1, 1, 2))):
            retry_at += self.rng.randint(300, 1500)
            self.emit(
                retry_at,
                root.service,
                "ERROR",
                "The client retried and the request failed again",
                code=result.error_code,
                trace_id=trace_id,
                span_id=self.new_id("s", 8),
                status=result.http_status,
                latency_ms=self.rng.randint(5, 40),
                attrs={"endpoint": root.endpoint},
            )

    def _simulate_span(
        self, call: Call, start_ms: int, trace_id: str, active: ActiveFault | None
    ) -> SpanResult:
        """Simulate one span and its children; return how and when it ended."""
        span_start = start_ms + self.rng.randint(1, 3)
        span_id = self.new_id("s", 8)
        fault = active.fault if active else None
        is_fault_service = fault is not None and call.service == fault.fail_at
        host = fault.host if is_fault_service else None
        fault_hits_here = is_fault_service and (
            fault.endpoint is None or fault.endpoint == call.endpoint
        )

        if fault_hits_here and fault.mode == "error":
            return self._fail_here(call, span_start, trace_id, span_id, active, host)
        if fault_hits_here and fault.mode == "slow":
            return self._hang_here(call, span_start, trace_id, span_id, active, host)
        return self._run_with_children(call, span_start, trace_id, span_id, active, host)

    def _fail_here(
        self,
        call: Call,
        span_start: int,
        trace_id: str,
        span_id: str,
        active: ActiveFault,
        host: str | None,
    ) -> SpanResult:
        """The fault's own span fails after its scenario-specific delay."""
        fault = active.fault
        end = span_start + self.rng.randint(*fault.delay_ms)
        # A fault with a message but no code still logs it: real services often state the cause
        # in plain words only.
        if fault.origin_logs and (fault.code is not None or fault.message):
            self.emit(
                end,
                call.service,
                "ERROR",
                self._fill_template(fault.message, active, end - span_start),
                host=host,
                code=fault.code,
                trace_id=trace_id,
                span_id=span_id,
                status=500,
                latency_ms=end - span_start,
                attrs={"endpoint": call.endpoint},
            )
        # The code reaches the retry lines when the failing span is the edge service itself.
        return SpanResult(
            end, failed=True, latency_ms=end - span_start, error_code=fault.code, http_status=500
        )

    def _hang_here(
        self,
        call: Call,
        span_start: int,
        trace_id: str,
        span_id: str,
        active: ActiveFault,
        host: str | None,
    ) -> SpanResult:
        """The fault's own span succeeds, but far too slowly; callers time out first."""
        fault = active.fault
        hang_ms = self.rng.randint(*fault.delay_ms)
        end = span_start + hang_ms
        if fault.message:
            self.emit(
                end,
                call.service,
                "WARN",
                self._fill_template(fault.message, active, hang_ms),
                host=host,
                code=fault.code,
                trace_id=trace_id,
                span_id=span_id,
                status=200,
                latency_ms=hang_ms,
                attrs={"endpoint": call.endpoint},
            )
        return SpanResult(end, failed=False, latency_ms=hang_ms)

    def _run_with_children(
        self,
        call: Call,
        span_start: int,
        trace_id: str,
        span_id: str,
        active: ActiveFault | None,
        host: str | None,
    ) -> SpanResult:
        """A normal span: do some work, call each child in turn, fail if a child fails."""
        own_ms = self._own_latency(call.service)
        cursor = span_start + own_ms // 2
        timeout_ms = self.topology.call_timeout_ms.get(call.service, 10_000)
        for child in call.children:
            child_result = self._simulate_span(child, cursor, trace_id, active)
            if child_result.failed or child_result.latency_ms > timeout_ms:
                if child_result.failed:
                    failed_at = child_result.end_ms + self.rng.randint(5, 30)
                else:
                    failed_at = cursor + timeout_ms
                echo = active.fault.echoes.get(call.service) if active else None
                return self._log_caller_error(
                    call, child, failed_at, failed_at - span_start, trace_id, span_id, echo
                )
            cursor = child_result.end_ms + 1

        end = cursor + own_ms - own_ms // 2
        self.emit(
            end,
            call.service,
            "INFO",
            f"{call.endpoint} completed",
            host=host,
            trace_id=trace_id,
            span_id=span_id,
            status=200,
            latency_ms=end - span_start,
            attrs={"endpoint": call.endpoint},
        )
        return SpanResult(end, failed=False, latency_ms=end - span_start)

    def _log_caller_error(
        self,
        call: Call,
        child: Call,
        failed_at: int,
        waited_ms: int,
        trace_id: str,
        span_id: str,
        echo: Echo | None,
    ) -> SpanResult:
        """The caller logs its own error (the "echo") when a downstream call fails."""
        echo = echo or DEFAULT_ECHO
        self.emit(
            failed_at,
            call.service,
            echo.level,
            echo.message.format(child=child.service.value, ms=waited_ms),
            code=echo.code,
            trace_id=trace_id,
            span_id=span_id,
            status=echo.http_status,
            latency_ms=waited_ms,
            attrs={"endpoint": call.endpoint},
        )
        return SpanResult(
            failed_at,
            failed=True,
            latency_ms=waited_ms,
            error_code=echo.code,
            http_status=echo.http_status,
        )

    def _fill_template(self, template: str, active: ActiveFault, elapsed_ms: int) -> str:
        """A fault message with its placeholders filled in."""
        return template.format(
            ms=elapsed_ms,
            pool=active.pool_size,
            waiting=self.rng.randint(12, 60),
            kid=active.key_id,
            skew=self.rng.randint(60, 140),
        )

    def _consume_order_event(self, published_ms: int, trace_id: str) -> None:
        """notification-service picks up the order event a little after checkout succeeds."""
        start = published_ms + self.rng.randint(300, 2500)
        latency_ms = self._own_latency(ServiceId.NOTIFICATION_SERVICE)
        self.emit(
            start + latency_ms,
            ServiceId.NOTIFICATION_SERVICE,
            "INFO",
            "Read the order event from orders.created and queued the confirmation email",
            trace_id=trace_id,
            span_id=self.new_id("s", 8),
            status=200,
            latency_ms=latency_ms,
            attrs={"endpoint": "consume orders.created"},
        )

    # ------------------------------------------------------------------ background traffic
    def simulate_period(self, total_ms: int, windows: list[Window]) -> None:
        """Generate request traffic, health checks and benign noise for the whole period."""
        request_types = list(self.topology.request_types.items())
        weights = [weight for _, (weight, _) in request_types]
        for minute in range(total_ms // MINUTE_MS):
            minute_start = minute * MINUTE_MS
            hour_of_day = (minute_start / 3_600_000) % 24
            requests_per_minute = (
                5.0 + 2.5 * math.sin(2 * math.pi * (hour_of_day - 9) / 24)
            ) * self.topology.traffic_scale
            window = _window_at(windows, minute_start)
            faults = window.faults if window else []

            for _ in range(_poisson(self.rng, requests_per_minute)):
                request_start = minute_start + self.rng.randrange(MINUTE_MS)
                _, (_, root) = self.rng.choices(request_types, weights)[0]
                self.simulate_request(request_start, root, faults)

            if minute % 5 == 0:
                self._health_checks(minute_start)

            noise_rate = 0.5 * (window.noise_factor if window else 1.0)
            for _ in range(_poisson(self.rng, noise_rate)):
                self._benign_noise(minute_start + self.rng.randrange(MINUTE_MS))

    def _health_checks(self, minute_start: int) -> None:
        """One health-check line per host for the minute."""
        for service in self.topology.hosts:
            self.emit(
                minute_start + self.rng.randrange(MINUTE_MS),
                service,
                "INFO",
                "Health check passed",
                latency_ms=self.rng.randint(1, 5),
                attrs={"endpoint": "/healthz"},
            )

    def _benign_noise(self, at_ms: int) -> None:
        """Everyday warnings that have nothing to do with incidents."""
        if self._noise is not None:
            self._noise(self, at_ms)
            return
        kind = self.rng.randrange(5)
        if kind == 0:
            self.emit(
                at_ms,
                ServiceId.POSTGRES_PAYMENTS,
                "WARN",
                f"Slow query on table charges took {self.rng.randint(250, 900)} ms",
                code="DB-2001",
                latency_ms=self.rng.randint(250, 900),
            )
        elif kind == 1:
            self.emit(
                at_ms,
                ServiceId.API_GATEWAY,
                "WARN",
                "Client sent too many requests, sent HTTP 429",
                code="GW-4290",
                status=429,
                trace_id=self.new_id("c", 12),
            )
        elif kind == 2:
            self.emit(
                at_ms,
                ServiceId.AUTH_SERVICE,
                "WARN",
                "Login failed: wrong username or password",
                code="AUTH-4012",
                status=401,
                trace_id=self.new_id("c", 12),
                attrs={"user_id": f"u-{self.rng.randint(10000, 99999)}"},
            )
        elif kind == 3:
            self.emit(
                at_ms,
                ServiceId.ORDER_SERVICE,
                "WARN",
                "Order lookup found no matching order",
                code="ORD-4040",
                status=404,
                trace_id=self.new_id("c", 12),
            )
        else:
            attempts = self.rng.randint(1, 2)
            self.emit(
                at_ms,
                ServiceId.ORDER_SERVICE,
                "WARN",
                f"Request to inventory-service succeeded on retry after {attempts} attempt(s)",
                trace_id=self.new_id("c", 12),
            )


# --------------------------------------------------------------------------- side signals
# Some faults show up outside request traces (OOM kills, consumer lag, disk warnings).


def _memory_leak_signals(sim: Simulator, active: ActiveFault) -> None:
    """Heap warnings before onset, then OOM kills and restarts while the fault is active."""
    inventory = ServiceId.INVENTORY_SERVICE
    for minute in range(15):
        at = active.onset_ms - (15 - minute) * MINUTE_MS + sim.rng.randrange(MINUTE_MS)
        heap_pct = 70 + minute * 2
        for host in HOSTS[inventory]:
            sim.emit(
                at,
                inventory,
                "WARN",
                f"Memory use is at {heap_pct}% of the 1Gi limit",
                host=host,
                attrs={"heap_pct": heap_pct},
            )
    at = active.onset_ms
    while at < active.end_ms:
        host = sim.rng.choice(HOSTS[inventory])
        sim.emit(
            at,
            inventory,
            "FATAL",
            "Out of memory: the container was killed (OOMKilled, memory limit 1Gi)",
            host=host,
            code="SYS-1370",
        )
        restarted_at = at + sim.rng.randint(20_000, 45_000)
        sim.emit(restarted_at, inventory, "INFO", "Container restarted", host=host)
        at += sim.rng.randint(3, 6) * MINUTE_MS


def _consumer_lag_signals(sim: Simulator, active: ActiveFault) -> None:
    """Consumer lag that keeps growing; above the threshold it becomes a NOTIF-4301 warning."""
    lag = 800
    at = active.onset_ms
    while at < active.end_ms:
        lag = int(lag * sim.rng.uniform(1.15, 1.35))
        over_threshold = lag > 5000
        sim.emit(
            at,
            ServiceId.NOTIFICATION_SERVICE,
            "WARN" if over_threshold else "INFO",
            f"Consumer lag: {lag} messages waiting on orders.created (alert above 5000)",
            code="NOTIF-4301" if over_threshold else None,
            attrs={"lag": lag},
        )
        at += sim.rng.randint(30_000, 60_000)


def _disk_filling_signals(sim: Simulator, active: ActiveFault) -> None:
    """Disk usage warnings on one broker in the minutes before it runs out of space."""
    for step in range(6):
        disk_pct = 94 + step
        sim.emit(
            active.onset_ms - (6 - step) * 2 * MINUTE_MS,
            ServiceId.KAFKA_BROKER,
            "WARN",
            f"Disk usage of the Kafka log directory /var/lib/kafka is at {disk_pct}%",
            host="kafka-1",
            attrs={"disk_pct": disk_pct},
        )


SIDE_SIGNALS: dict[str, Callable[[Simulator, ActiveFault], None]] = {
    "oom": _memory_leak_signals,
    "mq_lag": _consumer_lag_signals,
    "kafka_disk": _disk_filling_signals,
}


# --------------------------------------------------------------------------- utilities
def _window_at(windows: list[Window], at_ms: int) -> Window | None:
    """The incident window that contains `at_ms`, if any."""
    for window in windows:
        if window.start_ms <= at_ms <= window.end_ms:
            return window
    return None


def _poisson(rng: random.Random, mean: float) -> int:
    """Draw from a Poisson distribution (Knuth's method; fine for small means)."""
    threshold = math.exp(-mean)
    count, product = 0, 1.0
    while True:
        product *= rng.random()
        if product <= threshold:
            return count
        count += 1


def finalise(sim: Simulator, windows: list[Window], start: datetime) -> list[dict]:
    """Sort events, tag window lines, drop ~3 % of trace IDs, and convert times to UTC."""
    sim.events.sort(key=lambda e: (e["t"], e["service"], e["host"], e["message"]))
    window_starts = [window.start_ms for window in windows]
    finished = []
    for event in sim.events:
        index = bisect.bisect_right(window_starts, event["t"]) - 1
        in_window = index >= 0 and event["t"] <= windows[index].end_ms
        trace_id = event["correlation_id"]
        if trace_id and sim.rng.random() < 0.03:
            trace_id = None  # real logs lose trace context now and then
        timestamp = (start + timedelta(milliseconds=event["t"])).astimezone(UTC)
        finished.append(
            {
                "ts": timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "service": event["service"],
                "host": event["host"],
                "level": event["level"],
                "error_code": event["error_code"],
                "message": event["message"],
                "correlation_id": trace_id,
                "span_id": event["span_id"],
                "http_status": event["http_status"],
                "latency_ms": event["latency_ms"],
                "attrs": event["attrs"],
                "dataset_tag": windows[index].tag if in_window else None,
            }
        )
    return finished
