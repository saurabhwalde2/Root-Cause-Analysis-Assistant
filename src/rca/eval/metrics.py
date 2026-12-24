"""Pure metric functions (no I/O), unit-tested with hand-computed values in tests/eval/."""

import math
import re
from collections.abc import Iterable, Sequence

UNKNOWN = "UNKNOWN"

# USD per million tokens (input, output with thinking), paid tier, read on 2026-12-24 from
# https://aistudio.google.com/docs/pricing. The free tier costs nothing: these say what a run
# would cost on a paid key.
LIST_PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
}


def list_price_usd(model: str, tokens_in: int, tokens_out: int, tokens_thinking: int) -> float:
    """What these tokens cost at the paid list price (NaN for a model without a listed price)."""
    if model not in LIST_PRICES:
        return float("nan")
    price_in, price_out = LIST_PRICES[model]
    return (tokens_in * price_in + (tokens_out + tokens_thinking) * price_out) / 1_000_000


# --------------------------------------------------------------------------- retrieval
def recall_at_k(retrieved_doc_ids: Sequence[str], relevant: Sequence[str], k: int = 5) -> float:
    """Share of `relevant` documents found in the first `k` distinct retrieved documents."""
    if not relevant:
        return float("nan")
    top = list(dict.fromkeys(retrieved_doc_ids))[:k]
    return sum(1 for doc_id in relevant if doc_id in top) / len(relevant)


def reciprocal_rank(retrieved_doc_ids: Sequence[str], relevant: Sequence[str]) -> float:
    """1 / rank of the first relevant document (0 if none is retrieved)."""
    if not relevant:
        return float("nan")
    for rank, doc in enumerate(dict.fromkeys(retrieved_doc_ids), start=1):
        if doc in relevant:
            return 1.0 / rank
    return 0.0


# --------------------------------------------------------------------------- answers
def top1_correct(predicted: str, truth: str, difficulty: str) -> bool:
    """Strict: the predicted category is the labelled one (UNKNOWN for unknown incidents)."""
    if difficulty == "unknown":
        return predicted == UNKNOWN
    return predicted == truth


def top3_correct(
    predicted: str,
    alternatives: Iterable[str],
    truth: str,
    acceptable: Iterable[str],
    difficulty: str,
) -> bool:
    """The truth is the answer or one of the (at most two) alternatives.

    For ambiguous incidents any acceptable category counts. Unknown incidents are judged by
    `top1_correct` only, so they are always False here and excluded from the metric.
    """
    if difficulty == "unknown":
        return False
    answers = {predicted, *alternatives}
    accepted = {truth, *acceptable} if difficulty == "ambiguous" else {truth}
    return bool(answers & accepted)


def citation_validity(cited: Sequence[str], citable: Iterable[str]) -> float:
    """Share of cited IDs that were shown to the model in this run (1.0 if nothing is cited)."""
    if not cited:
        return 1.0
    allowed = set(citable)
    return sum(1 for ref in cited if ref in allowed) / len(cited)


# --------------------------------------------------------------------------- fixes
_STOPWORDS = {"the", "and", "for", "with", "from", "into", "back", "its", "any", "all"}
_PHRASES = {"roll back": "rollback", "fail over": "failover", "fail-over": "failover"}
_PREFIX = 5  # "restore" matches "restoring", "republish" matches "republished"


def _content_words(text: str) -> list[str]:
    """The words of `text` that carry meaning: 3+ letters, no stop words."""
    lowered = text.lower()
    for phrase, joined in _PHRASES.items():
        lowered = lowered.replace(phrase, joined)
    words = re.findall(r"[a-z0-9][a-z0-9_-]*", lowered)
    return [word for word in words if len(word) >= 3 and word not in _STOPWORDS]


def action_matched(action: str, fix_text: str, threshold: float = 2 / 3) -> bool:
    """True if at least `threshold` of the action's content words appear in the fix text.

    Words match on their first five letters, so "restore" finds "restoring".
    """
    wanted = _content_words(action)
    if not wanted:
        return False
    present = {word[:_PREFIX] for word in _content_words(fix_text)}
    found = sum(1 for word in wanted if word[:_PREFIX] in present)
    return found / len(wanted) >= threshold


def fix_coverage(key_actions: Sequence[str], fix_steps: Sequence[str]) -> float:
    """Share of the labelled key fix actions that some recommended step covers."""
    if not key_actions:
        return float("nan")
    fix_text = " ".join(fix_steps)
    return sum(1 for action in key_actions if action_matched(action, fix_text)) / len(key_actions)


# --------------------------------------------------------------------------- aggregates
def mean(values: Sequence[float]) -> float:
    """Mean of the values that are not NaN (NaN if there are none)."""
    numbers = [value for value in values if not math.isnan(value)]
    return sum(numbers) / len(numbers) if numbers else float("nan")


def percentile(values: Sequence[float], share: float) -> float:
    """Linear-interpolated percentile, `share` in [0, 1] (NaN for no values)."""
    ordered = sorted(values)
    if not ordered:
        return float("nan")
    position = (len(ordered) - 1) * share
    lower = math.floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95 % Wilson score interval for a proportion; sensible for small n and 0 % or 100 %."""
    if total == 0:
        return float("nan"), float("nan")
    rate = successes / total
    denominator = 1 + z * z / total
    centre = (rate + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)
