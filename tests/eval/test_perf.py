"""The performance report renders from recorded runs."""

from rca.eval.perf import render


def _run(latency_ms: int, wait_ms: int, cached: int) -> dict:
    """A recorded run row with the timings and calls the perf report reads."""
    return {
        "run_id": "r",
        "incident_id": "INC-2253",
        "latency_ms": latency_ms,
        "rate_limit_wait_ms": wait_ms,
        "llm_calls": 4,
        "tokens_in": 0 if cached else 4000,
        "tokens_out": 0 if cached else 500,
        "tokens_thinking": 0,
        "cached": cached,
        "model_ms": 0 if cached else 5000,
    }


def test_render_splits_cached_and_uncached_runs() -> None:
    runs = [_run(20_000, 12_000, 0), _run(1_500, 0, 4)]
    steps = [{"agent_name": "solution", "duration_ms": 3000}]
    text = render("dev-x-llm", runs, steps, [600, 700])
    assert "| all runs | 2 | 4.8 / 7.7 |" in text  # own time: 8.0 and 1.5 s
    assert "| model calls from the cache | 1 | 1.5 / 1.5 |" in text
    assert "| no cache hits | 1 | 8.0 / 8.0 | 5.0 | 12.0 |" in text
    assert "| solution | 1 | 3.00 | 3.00 |" in text and "2 searches, p50 650 ms" in text
