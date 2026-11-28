"""Trace-based log simulation: baseline traffic plus fault injection.

Times are integer milliseconds from the simulation start; they become UTC timestamps only when
written. Every random choice comes from the `random.Random` passed in, so output is byte-stable.
"""

import bisect
import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from rca.data_gen.scenarios import Echo, Fault
from rca.data_gen.topology import (
    BASE_LATENCY_MS,
    CALL_TIMEOUT_MS,
    HOSTS,
    REQUEST_TYPES,
    Call,
    emits_logs,
)
from rca.taxonomy import ServiceId

S = ServiceId
MIN = 60_000


@dataclass
class ActiveFault:
    fault: Fault
    onset_ms: int
    end_ms: int
    ramp_ms: int
    tag: str
    pool: int = 10  # values used in message templates
    kid: str = "k-2026-11"

    def share(self, t: int) -> float:
        if t < self.onset_ms or t > self.end_ms:
            return 0.0
        progress = min(1.0, (t - self.onset_ms) / self.ramp_ms)
        return 0.2 + (self.fault.max_share - 0.2) * progress


@dataclass
class Window:
    """An incident window: every line inside it gets the window's opaque tag."""

    start_ms: int
    end_ms: int
    tag: str
    faults: list[ActiveFault] = field(default_factory=list)
    noise_factor: float = 1.0


class Simulator:
    def __init__(self, rng: random.Random, start: datetime, versions: dict[ServiceId, list]):
        self.rng = rng
        self.start = start
        self._versions = versions  # service -> sorted [(ms, version)]
        self.events: list[dict] = []
        self.skew = {h: rng.randint(-30, 30) for svc in HOSTS for h in HOSTS[svc]}
        self._last_gateway_code: str | None = None
        self._last_gateway_status: int | None = None

    # ------------------------------------------------------------------ helpers
    def _id(self, prefix: str, n: int) -> str:
        return f"{prefix}-{self.rng.getrandbits(n * 4):0{n}x}"

    def _version(self, service: ServiceId, t: int) -> str | None:
        timeline = self._versions.get(service)
        if not timeline:
            return None
        i = bisect.bisect_right([ms for ms, _ in timeline], t) - 1
        return timeline[max(i, 0)][1]

    def _latency(self, service: ServiceId) -> int:
        mean, spread = BASE_LATENCY_MS[service]
        return max(1, int(self.rng.gauss(mean, spread)))

    def emit(
        self,
        t: int,
        service: ServiceId,
        level: str,
        message: str,
        *,
        host: str | None = None,
        code: str | None = None,
        corr: str | None = None,
        span: str | None = None,
        status: int | None = None,
        latency: int | None = None,
        attrs: dict | None = None,
    ) -> None:
        if not emits_logs(service):
            return
        host = host or self.rng.choice(HOSTS[service])
        a = dict(attrs or {})
        version = self._version(service, t)
        if version:
            a["version"] = version
        self.events.append(
            {
                "t": t + self.skew.get(host, 0),
                "service": service.value,
                "host": host,
                "level": level,
                "error_code": code,
                "message": message,
                "correlation_id": corr,
                "span_id": span,
                "http_status": status,
                "latency_ms": latency,
                "attrs": a,
            }
        )

    # ------------------------------------------------------------------ one request
    def run_request(self, t0: int, root: Call, faults: list[ActiveFault]) -> None:
        corr = self._id("c", 12)
        # Decide once per trace which fault (if any) hits it.
        chosen: ActiveFault | None = None
        for af in faults:
            if root.contains(af.fault.fail_at) and self.rng.random() < af.share(t0):
                chosen = af
                break
        end, failed, _ = self._span(root, t0, corr, chosen)
        if failed and root.service == S.API_GATEWAY:
            for _ in range(self.rng.choice((0, 1, 1, 2))):  # client retries hit the gateway again
                end += self.rng.randint(300, 1500)
                self.emit(
                    end,
                    S.API_GATEWAY,
                    "ERROR",
                    "retry from client failed; upstream still failing",
                    code=self._last_gateway_code,
                    corr=corr,
                    span=self._id("s", 8),
                    status=self._last_gateway_status,
                    latency=self.rng.randint(5, 40),
                    attrs={"endpoint": root.endpoint},
                )
        elif not failed and root.endpoint == "POST /checkout":
            self._consume_order_event(end, corr)

    def _span(
        self, call: Call, start: int, corr: str, af: ActiveFault | None
    ) -> tuple[int, bool, int]:
        """Simulate `call`; return (end_ms, failed, latency_ms)."""
        t = start + self.rng.randint(1, 3)
        span = self._id("s", 8)
        attrs = {"endpoint": call.endpoint}
        f = af.fault if af else None
        host = None
        if f and call.service == f.fail_at:
            host = f.host or None
        hit = (
            f is not None
            and call.service == f.fail_at
            and (f.endpoint is None or f.endpoint == call.endpoint)
        )

        if hit and f.mode == "error":
            end = t + self.rng.randint(*f.delay_ms)
            if f.origin_logs and f.code is not None:
                self.emit(
                    end,
                    call.service,
                    "ERROR",
                    self._fill(f.message, af, end - t),
                    host=host,
                    code=f.code,
                    corr=corr,
                    span=span,
                    status=500,
                    latency=end - t,
                    attrs=attrs,
                )
            return end, True, end - t

        if hit and f.mode == "slow":
            hang = self.rng.randint(*f.delay_ms)
            end = t + hang
            if f.message:
                self.emit(
                    end,
                    call.service,
                    "WARN",
                    self._fill(f.message, af, hang),
                    host=host,
                    code=f.code,
                    corr=corr,
                    span=span,
                    status=200,
                    latency=hang,
                    attrs=attrs,
                )
            return end, False, hang

        own = self._latency(call.service)
        cursor = t + own // 2
        for child in call.children:
            c_end, c_failed, c_lat = self._span(child, cursor, corr, af)
            timeout = CALL_TIMEOUT_MS.get(call.service, 10_000)
            if c_failed or c_lat > timeout:
                fail_t = c_end + self.rng.randint(5, 30) if c_failed else cursor + timeout
                echo = f.echoes.get(call.service) if f else None
                self._echo(call, fail_t, corr, span, echo, child, fail_t - t, attrs)
                return fail_t, True, fail_t - t
            cursor = c_end + 1
        end = cursor + own - own // 2
        self.emit(
            end,
            call.service,
            "INFO",
            f"{call.endpoint} completed",
            host=host,
            corr=corr,
            span=span,
            status=200,
            latency=end - t,
            attrs=attrs,
        )
        return end, False, end - t

    def _echo(
        self,
        call: Call,
        t: int,
        corr: str,
        span: str,
        echo: Echo | None,
        child: Call,
        waited: int,
        attrs: dict,
    ) -> None:
        echo = echo or Echo(None, "downstream call to {child} failed", 502)
        msg = echo.message.format(child=child.service.value, ms=waited)
        if call.service == S.API_GATEWAY:
            self._last_gateway_code, self._last_gateway_status = echo.code, echo.http_status
        self.emit(
            t,
            call.service,
            echo.level,
            msg,
            code=echo.code,
            corr=corr,
            span=span,
            status=echo.http_status,
            latency=waited,
            attrs=attrs,
        )

    def _fill(self, template: str, af: ActiveFault, ms: int) -> str:
        return template.format(
            ms=ms,
            pool=af.pool,
            waiting=self.rng.randint(12, 60),
            kid=af.kid,
            skew=self.rng.randint(60, 140),
        )

    def _consume_order_event(self, t: int, corr: str) -> None:
        start = t + self.rng.randint(300, 2500)
        lat = self._latency(S.NOTIFICATION_SERVICE)
        self.emit(
            start + lat,
            S.NOTIFICATION_SERVICE,
            "INFO",
            "consumed orders.created; email queued",
            corr=corr,
            span=self._id("s", 8),
            status=200,
            latency=lat,
            attrs={"endpoint": "consume orders.created"},
        )

    # ------------------------------------------------------------------ background
    def baseline(self, total_ms: int, windows: list[Window]) -> None:
        """Generate request traffic, health checks and benign noise for the whole period."""
        types = list(REQUEST_TYPES.items())
        weights = [w for _, (w, _) in types]
        for minute in range(total_ms // MIN):
            t_min = minute * MIN
            hour = (t_min / 3_600_000) % 24
            rate = 5.0 + 2.5 * math.sin(2 * math.pi * (hour - 9) / 24)  # busier in the day
            win = _window_at(windows, t_min)
            faults = win.faults if win else []
            for _ in range(_poisson(self.rng, rate)):
                t = t_min + self.rng.randrange(MIN)
                _, (_, root) = self.rng.choices(types, weights)[0]
                self.run_request(t, root, faults)
            if minute % 5 == 0:
                for svc in HOSTS:
                    self.emit(
                        t_min + self.rng.randrange(MIN),
                        svc,
                        "INFO",
                        "health check ok",
                        latency=self.rng.randint(1, 5),
                        attrs={"endpoint": "/healthz"},
                    )
            noise = 0.5 * (win.noise_factor if win else 1.0)
            for _ in range(_poisson(self.rng, noise)):
                self._benign(t_min + self.rng.randrange(MIN))

    def _benign(self, t: int) -> None:
        kind = self.rng.randrange(5)
        if kind == 0:
            self.emit(
                t,
                S.POSTGRES_PAYMENTS,
                "WARN",
                f"slow query: SELECT ... FROM charges ({self.rng.randint(250, 900)}ms)",  # noqa: S608 log text, not SQL
                code="DB-2001",
                latency=self.rng.randint(250, 900),
            )
        elif kind == 1:
            self.emit(
                t,
                S.API_GATEWAY,
                "WARN",
                "client exceeded request rate; responding 429",
                code="GW-4290",
                status=429,
                corr=self._id("c", 12),
            )
        elif kind == 2:
            self.emit(
                t,
                S.AUTH_SERVICE,
                "WARN",
                "login failed: invalid credentials",
                code="AUTH-4012",
                status=401,
                corr=self._id("c", 12),
                attrs={"user_id": f"u-{self.rng.randint(10000, 99999)}"},
            )
        elif kind == 3:
            self.emit(
                t,
                S.ORDER_SERVICE,
                "WARN",
                "order lookup returned no result",
                code="ORD-4040",
                status=404,
                corr=self._id("c", 12),
            )
        else:
            self.emit(
                t,
                S.ORDER_SERVICE,
                "WARN",
                f"retry succeeded calling inventory-service after {self.rng.randint(1, 2)} "
                "attempt(s)",
                corr=self._id("c", 12),
            )


# ---------------------------------------------------------------------- side signals
def _side_oom(sim: Simulator, af: ActiveFault) -> None:
    """Heap warnings before onset, then OOM kills and restarts while the fault is active."""
    for i in range(15):
        t = af.onset_ms - (15 - i) * MIN + sim.rng.randrange(MIN)
        pct = 70 + i * 2
        for host in HOSTS[S.INVENTORY_SERVICE]:
            sim.emit(
                t,
                S.INVENTORY_SERVICE,
                "WARN",
                f"heap usage {pct}% of 1Gi limit",
                host=host,
                attrs={"heap_pct": pct},
            )
    t = af.onset_ms
    while t < af.end_ms:
        host = sim.rng.choice(HOSTS[S.INVENTORY_SERVICE])
        sim.emit(
            t,
            S.INVENTORY_SERVICE,
            "FATAL",
            "container killed: OOMKilled (memory limit 1Gi)",
            host=host,
            code="SYS-1370",
        )
        sim.emit(
            t + sim.rng.randint(20_000, 45_000),
            S.INVENTORY_SERVICE,
            "INFO",
            "container restarted",
            host=host,
        )
        t += sim.rng.randint(3, 6) * MIN


def _side_mq_lag(sim: Simulator, af: ActiveFault) -> None:
    lag = 800
    t = af.onset_ms
    while t < af.end_ms:
        lag = int(lag * sim.rng.uniform(1.15, 1.35))
        level = "WARN" if lag > 5000 else "INFO"
        sim.emit(
            t,
            S.NOTIFICATION_SERVICE,
            level,
            f"consumer lag {lag} messages on orders.created (threshold 5000)",
            code="NOTIF-4301" if lag > 5000 else None,
            attrs={"lag": lag},
        )
        t += sim.rng.randint(30_000, 60_000)


def _side_kafka_disk(sim: Simulator, af: ActiveFault) -> None:
    for i in range(6):
        t = af.onset_ms - (6 - i) * 2 * MIN
        sim.emit(
            t,
            S.KAFKA_BROKER,
            "WARN",
            f"log dir /var/lib/kafka usage {94 + i}%",
            host="kafka-1",
            attrs={"disk_pct": 94 + i},
        )


SIDE_SIGNALS: dict[str, Callable[[Simulator, ActiveFault], None]] = {
    "oom": _side_oom,
    "mq_lag": _side_mq_lag,
    "kafka_disk": _side_kafka_disk,
}


# ---------------------------------------------------------------------- utilities
def _window_at(windows: list[Window], t: int) -> Window | None:
    for w in windows:
        if w.start_ms <= t <= w.end_ms:
            return w
    return None


def _poisson(rng: random.Random, lam: float) -> int:
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def finalise(sim: Simulator, windows: list[Window], start: datetime) -> list[dict]:
    """Sort events, tag window lines, drop ~3 % of correlation IDs, convert times to UTC."""
    sim.events.sort(key=lambda e: (e["t"], e["service"], e["host"], e["message"]))
    starts = [w.start_ms for w in windows]
    out = []
    for e in sim.events:
        i = bisect.bisect_right(starts, e["t"]) - 1
        tag = windows[i].tag if i >= 0 and e["t"] <= windows[i].end_ms else None
        corr = e["correlation_id"]
        if corr and sim.rng.random() < 0.03:
            corr = None
        ts = start + timedelta(milliseconds=e["t"])
        out.append(
            {
                "ts": ts.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "service": e["service"],
                "host": e["host"],
                "level": e["level"],
                "error_code": e["error_code"],
                "message": e["message"],
                "correlation_id": corr,
                "span_id": e["span_id"],
                "http_status": e["http_status"],
                "latency_ms": e["latency_ms"],
                "attrs": e["attrs"],
                "dataset_tag": tag,
            }
        )
    return out
