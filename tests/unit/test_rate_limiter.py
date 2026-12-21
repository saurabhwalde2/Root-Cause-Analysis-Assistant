"""Token bucket pacing, the daily quota stop and the failure pause, on a fake clock."""

import logging

import pytest

from rca.errors import QuotaExhausted
from rca.llm.rate_limiter import DailyQuota, FailurePause, TokenBucket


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


def test_daily_quota_warns_once_at_each_level_and_again_the_next_day(caplog) -> None:
    caplog.set_level(logging.WARNING)
    used = {"m": 199}
    q = DailyQuota(500, 0.5, count_today=used.get, warn_fraction=0.4)
    q.check("m")
    assert caplog.messages == []
    for used["m"] in (200, 201):
        q.check("m")
    assert len(caplog.messages) == 1 and "200 of 500" in caplog.messages[0]
    for used["m"] in (250, 251):
        with pytest.raises(QuotaExhausted):
            q.check("m")
    assert len(caplog.messages) == 2 and "stopped" in caplog.messages[1]
    used["m"] = 0  # a new quota day
    q.check("m")
    used["m"] = 200
    q.check("m")
    assert len(caplog.messages) == 3


def test_five_failures_in_a_row_pause_then_one_test_request_decides() -> None:
    clock = FakeClock()
    pause = FailurePause(5, 300, clock=clock)
    assert [pause.failed() for _ in range(5)] == [False] * 4 + [True]
    assert pause.paused and not pause.allow()
    clock.t = 299
    assert not pause.allow()
    clock.t = 300
    assert pause.allow() and not pause.allow()  # one test request, nobody else
    assert pause.failed()  # the test failed: another full pause
    clock.t = 599
    assert not pause.allow()
    clock.t = 600
    assert pause.allow() and pause.succeeded()
    assert not pause.paused and pause.allow() and pause.allow()


def test_a_success_restarts_the_failure_count() -> None:
    pause = FailurePause(2, 300)
    assert not pause.failed() and not pause.succeeded() and not pause.failed()
    assert not pause.paused


def test_a_test_request_that_was_never_sent_frees_its_slot() -> None:
    clock = FakeClock()
    pause = FailurePause(1, 300, clock=clock)
    pause.failed()
    clock.t = 300
    assert pause.allow()
    pause.release()
    assert pause.allow()


def test_zero_turns_the_pause_off() -> None:
    pause = FailurePause(0, 300)
    assert not any(pause.failed() for _ in range(20)) and pause.allow()
