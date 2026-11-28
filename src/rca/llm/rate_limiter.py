"""Client-side rate limiting: a token bucket per model (RPM) and a daily quota guard (RPD)."""

import threading
import time
from collections.abc import Callable

from rca.errors import QuotaExhausted


class TokenBucket:
    """Allows `rate_per_min` requests per minute with a small burst; `acquire` blocks."""

    def __init__(
        self,
        rate_per_min: float,
        burst: int = 3,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._rate = rate_per_min / 60.0
        self._cap = float(burst)
        self._tokens = float(burst)
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = threading.Lock()

    def acquire(self) -> int:
        """Take one token, waiting if needed; return the milliseconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                self._tokens = min(self._cap, self._tokens + (now - self._last) * self._rate)
                self._last = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return int(waited * 1000)
                need = (1 - self._tokens) / self._rate
            self._sleep(need)
            waited += need


class DailyQuota:
    """Refuses requests once today's count reaches `stop_fraction` of the real daily limit."""

    def __init__(self, rpd: int, stop_fraction: float, count_today: Callable[[str], int]) -> None:
        self._limit = int(rpd * stop_fraction)
        self._count = count_today

    def check(self, model: str) -> None:
        used = self._count(model)
        if used >= self._limit:
            raise QuotaExhausted(f"{model}: {used} requests today, stop at {self._limit}")

    def remaining(self, model: str) -> int:
        return max(0, self._limit - self._count(model))
