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
        """Start full: `burst` requests may go at once."""
        self._rate = rate_per_min / 60.0
        self._cap = float(burst)
        self._tokens = float(burst)
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = threading.Lock()

    def acquire(self, max_wait_s: float | None = None) -> int | None:
        """Take one token, waiting if needed; return the milliseconds waited.

        With `max_wait_s`, give up without taking a token (and return None) as soon as the
        wait would run past it, so a caller with a deadline never sleeps through it.
        """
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
            if max_wait_s is not None and waited + need > max_wait_s:
                return None
            self._sleep(need)
            waited += need


class DailyQuota:
    """Refuses requests once today's count reaches `stop_fraction` of the real daily limit."""

    def __init__(self, rpd: int, stop_fraction: float, count_today: Callable[[str], int]) -> None:
        """Stop at `stop_fraction` of the real daily limit `rpd`."""
        self._limit = int(rpd * stop_fraction)
        self._count = count_today

    def check(self, model: str) -> None:
        """Raise QuotaExhausted if `model` has reached today's stop."""
        used = self._count(model)
        if used >= self._limit:
            raise QuotaExhausted(f"{model}: {used} requests today, stop at {self._limit}")
