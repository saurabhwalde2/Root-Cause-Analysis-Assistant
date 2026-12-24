"""Client-side limits per model: a token bucket (RPM), a daily quota guard (RPD) and a pause
after repeated failures."""

import logging
import threading
import time
from collections.abc import Callable

from rca.errors import QuotaExhausted

log = logging.getLogger(__name__)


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
    """Refuses requests once today's count reaches `stop_fraction` of the real daily limit.

    Logs a warning once at `warn_fraction` and once at the stop, per model and quota day.
    """

    def __init__(
        self,
        rpd: int,
        stop_fraction: float,
        count_today: Callable[[str], int],
        warn_fraction: float = 1.0,
    ) -> None:
        """Warn and stop at these fractions of the real daily limit `rpd`."""
        self._rpd = rpd
        self._limit = int(rpd * stop_fraction)
        self._warn_at = int(rpd * warn_fraction)
        self._count = count_today
        self._logged: dict[str, int] = {}  # model -> 0 nothing, 1 warning, 2 stop

    def exhausted(self, model: str) -> bool:
        """True if `model` has reached today's stop."""
        return self._count(model) >= self._limit

    def check(self, model: str) -> None:
        """Raise QuotaExhausted if `model` has reached today's stop."""
        used = self._count(model)
        level = 2 if used >= self._limit else 1 if used >= self._warn_at else 0
        if level > self._logged.get(model, 0):
            state = "stopped until the quota resets" if level == 2 else f"stops at {self._limit}"
            log.warning("%s: %d of %d daily requests used; %s", model, used, self._rpd, state)
        self._logged[model] = level  # the count falls on a new quota day, so this starts over
        if used >= self._limit:
            raise QuotaExhausted(f"{model}: {used} requests today, stop at {self._limit}")


class FailurePause:
    """Leaves one model alone for `pause_s` after `after` failures in a row (0 = never).

    Then one request may test it: a success ends the pause, a failure starts another.
    """

    def __init__(
        self, after: int, pause_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        """Start with no failures."""
        self._after = after
        self._pause_s = pause_s
        self._clock = clock
        self._failures = 0
        self._until: float | None = None
        self._testing = False
        self._lock = threading.Lock()

    @property
    def paused(self) -> bool:
        """True from the last failure that started a pause until a request succeeds."""
        return self._until is not None

    def allow(self) -> bool:
        """True if a request may go now; after the pause, only one at a time (the test)."""
        with self._lock:
            if self._until is None:
                return True
            if self._testing or self._clock() < self._until:
                return False
            self._testing = True
            return True

    def succeeded(self) -> bool:
        """Count a success; True if it ended a pause."""
        with self._lock:
            ended = self._until is not None
            self._failures, self._until, self._testing = 0, None, False
            return ended

    def failed(self) -> bool:
        """Count a failure; True if it started a pause (or another one, after a test)."""
        with self._lock:
            self._failures += 1
            starts = self._testing or (self._until is None and 0 < self._after <= self._failures)
            if starts:
                self._until, self._testing = self._clock() + self._pause_s, False
            return starts

    def release(self) -> None:
        """An allowed request ended without saying anything about the model; free its slot."""
        with self._lock:
            self._testing = False
