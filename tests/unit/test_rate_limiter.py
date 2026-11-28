import pytest

from rca.errors import QuotaExhausted
from rca.llm.rate_limiter import DailyQuota, TokenBucket


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def test_bucket_allows_a_burst_then_paces_to_the_rate() -> None:
    clock = FakeClock()
    bucket = TokenBucket(12, burst=3, clock=clock, sleep=clock.sleep)  # 12/min = one per 5 s
    waits = [bucket.acquire() for _ in range(5)]
    assert waits[:3] == [0, 0, 0]
    assert waits[3] == pytest.approx(5000, abs=1) and waits[4] == pytest.approx(5000, abs=1)


def test_daily_quota_stops_at_the_fraction() -> None:
    q = DailyQuota(500, 0.9, count_today=lambda m: 449)
    q.check("m")
    assert q.remaining("m") == 1
    with pytest.raises(QuotaExhausted):
        DailyQuota(500, 0.9, count_today=lambda m: 450).check("m")
