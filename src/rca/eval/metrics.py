"""Pure metric functions (no I/O), unit-tested with hand-computed values."""

from collections.abc import Sequence


def recall_at_k(retrieved_doc_ids: Sequence[str], relevant: Sequence[str], k: int = 5) -> float:
    """Share of `relevant` documents found in the first `k` distinct retrieved documents."""
    if not relevant:
        return float("nan")
    top = list(dict.fromkeys(retrieved_doc_ids))[:k]
    return sum(1 for d in relevant if d in top) / len(relevant)


def reciprocal_rank(retrieved_doc_ids: Sequence[str], relevant: Sequence[str]) -> float:
    """1 / rank of the first relevant document (0 if none is retrieved)."""
    if not relevant:
        return float("nan")
    for rank, doc in enumerate(dict.fromkeys(retrieved_doc_ids), start=1):
        if doc in relevant:
            return 1.0 / rank
    return 0.0


def mean(values: Sequence[float]) -> float:
    vals = [v for v in values if v == v]  # drop NaN
    return sum(vals) / len(vals) if vals else float("nan")
