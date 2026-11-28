"""Evaluation metrics against hand-computed values."""

import math

import pytest

from rca.eval.metrics import (
    action_matched,
    citation_validity,
    fix_coverage,
    mean,
    percentile,
    recall_at_k,
    reciprocal_rank,
    top1_correct,
    top3_correct,
    wilson_interval,
)


def test_recall_and_reciprocal_rank() -> None:
    retrieved = ["KI-007", "KI-007", "PM-2025-004", "RB-DB-01", "KI-002", "KI-003", "KI-011"]
    # distinct order: KI-007, PM-2025-004, RB-DB-01, KI-002, KI-003 | KI-011 is 6th
    assert recall_at_k(retrieved, ["KI-007", "KI-011"]) == 0.5
    assert reciprocal_rank(retrieved, ["RB-DB-01"]) == pytest.approx(1 / 3)
    assert reciprocal_rank(retrieved, ["KI-999"]) == 0.0
    assert math.isnan(recall_at_k(retrieved, []))  # unknown incidents have no relevant docs


def test_top1_is_strict_and_unknown_means_abstaining() -> None:
    assert top1_correct("DB_POOL_EXHAUSTION", "DB_POOL_EXHAUSTION", "known")
    assert not top1_correct("CACHE_TIMEOUT", "DB_POOL_EXHAUSTION", "ambiguous")
    assert top1_correct("UNKNOWN", "UNKNOWN", "unknown")
    assert not top1_correct("CACHE_TIMEOUT", "UNKNOWN", "unknown")


def test_top3_counts_alternatives_and_acceptable_categories_for_ambiguous_only() -> None:
    assert top3_correct("CACHE_TIMEOUT", ["DB_POOL_EXHAUSTION"], "DB_POOL_EXHAUSTION", [], "noisy")
    ambiguous = ("DNS_FAILURE", [], "AUTH_KEY_MISMATCH", ["DNS_FAILURE"])
    assert top3_correct(*ambiguous, "ambiguous")
    assert not top3_correct(*ambiguous, "known")  # acceptable answers apply to ambiguous cases
    assert not top3_correct("UNKNOWN", [], "UNKNOWN", [], "unknown")


def test_citation_validity() -> None:
    assert citation_validity(
        ["kb:KI-007#c1", "log:5", "kb:KI-999#c1"], ["kb:KI-007#c1", "log:5"]
    ) == (pytest.approx(2 / 3))
    assert citation_validity([], ["log:5"]) == 1.0


@pytest.mark.parametrize(
    ("action", "fix", "expected"),
    [
        ("restore previous signing key", "Restoring the previous JWT signing key", True),
        ("rollback inventory-service deploy", "Roll back the inventory-service deploy", True),
        ("fail over to backup payment provider", "Failover to the backup provider", True),
        ("flush DNS cache", "Restart the DNS resolver pods", False),  # 1 of 3 words
        ("increase DB pool size", "Increase the pool size of the DB", True),
    ],
)
def test_action_matching(action: str, fix: str, expected: bool) -> None:
    assert action_matched(action, fix) is expected


def test_fix_coverage() -> None:
    steps = ["Restore the previous signing key.", "Notify the auth team."]
    assert fix_coverage(["restore previous signing key", "republish key set"], steps) == 0.5
    assert math.isnan(fix_coverage([], steps))


def test_aggregates() -> None:
    assert mean([1.0, float("nan"), 3.0]) == 2.0
    assert percentile([4, 1, 3, 2], 0.5) == 2.5
    assert percentile(list(range(1, 21)), 0.95) == pytest.approx(19.05)
    low, high = wilson_interval(0, 4)  # 0/4 still allows up to ~49 %
    assert low == 0.0 and high == pytest.approx(0.4899, abs=1e-4)
    low, high = wilson_interval(19, 25)
    assert (round(low, 3), round(high, 3)) == (0.566, 0.885)
