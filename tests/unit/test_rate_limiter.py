"""Token bucket pacing and the daily quota stop, on a fake clock."""

import pytest

from rca.errors import QuotaExhausted
from rca.llm.rate_limiter import DailyQuota, TokenBucket


class FakeClock:
    """A clock that only moves when the bucket sleeps."""

    def __init__(self) -> None:
        """Start at zero."""
        self.t = 0.0

    def __call__(self) -> float:
        """The current fake time in seconds."""
        return self.t

    def sleep(self, s: float) -> None:
        """Advance the clock instead of waiting."""
        self.t += s


def test_bucket_allows_a_burst_then_paces_to_the_rate() -> None:
    clock = FakeClock()
    bucket = TokenBucket(12, burst=3, clock=clock, sleep=clock.sleep)  # 12/min = one per 5 s
    waits = [bucket.acquire() for _ in range(5)]
    assert waits[:3] == [0, 0, 0]
    assert waits[3] == pytest.approx(5000, abs=1) and waits[4] == pytest.approx(5000, abs=1)


def test_daily_quota_stops_at_the_fraction() -> None:
    q = DailyQuota(500, 0.9, count_today=lambda m: 449)
    q.check("m")  # one request still allowed
    with pytest.raises(QuotaExhausted):
        DailyQuota(500, 0.9, count_today=lambda m: 450).check("m")


def test_bucket_gives_up_without_a_token_when_the_wait_is_too_long() -> None:
    clock = FakeClock()
    bucket = TokenBucket(12, burst=1, clock=clock, sleep=clock.sleep)
    assert bucket.acquire() == 0
    assert bucket.acquire(max_wait_s=4.0) is None  # the next token is 5 s away
    assert clock.t == 0.0  # it did not sleep
    assert bucket.acquire(max_wait_s=6.0) == pytest.approx(5000, abs=1)
