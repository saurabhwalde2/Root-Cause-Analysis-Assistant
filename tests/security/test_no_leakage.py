"""Nothing the evaluator knows may be findable by the assistant (spec §4.5)."""

import json
import re
from pathlib import Path

import pytest

from rca.taxonomy import RootCauseCategory


def _jsonl(path: Path) -> list[dict]:
    """The records of a JSONL file."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture(scope="module")
def kb_text(small_dataset: Path) -> str:
    """Every KB document of the small dataset, as one text."""
    return "\n".join(
        p.read_text(encoding="utf-8") for p in sorted((small_dataset / "kb").rglob("*.md"))
    )


LABELS = [c.value for c in RootCauseCategory if c != RootCauseCategory.UNKNOWN]


def test_no_category_label_in_logs_or_tickets(small_dataset: Path) -> None:
    pattern = re.compile("|".join(LABELS))
    logs = _jsonl(small_dataset / "raw" / "logs.jsonl")
    tickets = _jsonl(small_dataset / "raw" / "incidents.jsonl")
    assert not [e["message"] for e in logs if pattern.search(e["message"])]
    assert not [t for t in tickets if pattern.search(t["title"] + t["symptom"])]


def test_kb_has_no_eval_incident_or_trace_ids(small_dataset: Path, kb_text: str) -> None:
    ids = {g["incident_id"] for g in _jsonl(small_dataset / "eval" / "ground_truth.jsonl")}
    corr = {e["correlation_id"] for e in _jsonl(small_dataset / "raw" / "logs.jsonl")}
    assert not [i for i in ids if i in kb_text]
    found = set(re.findall(r"c-[0-9a-f]{12}", kb_text))
    assert not (found & corr)


def _ngrams(text: str, n: int = 8) -> set[tuple[str, ...]]:
    """The set of word 8-grams in a text."""
    words = re.findall(r"[a-z0-9_-]+", text.lower())
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def test_no_shared_8_grams_between_labels_and_kb(small_dataset: Path, kb_text: str) -> None:
    labels = _jsonl(small_dataset / "eval" / "ground_truth.jsonl")
    label_text = " ".join(
        " ".join([*g["key_fix_actions"], g["scenario_type"], g["hidden_cause"] or ""])
        for g in labels
    )
    assert not (_ngrams(label_text) & _ngrams(kb_text))


# Words that would give away a hidden cause (the right answer there is UNKNOWN).
HIDDEN_TERMS = {
    "shop": ("AUTH-4011", "not yet valid", "clock", "deadlock", "worker pool"),
    "it": (
        "RAD-4011",
        "not valid yet",
        "clock",
        "MTU",
        "VPN-5041",
        "FS-5040",
        "deadlock",
        "WIFI-5041",
        "interference",
        "PROXY-5050",
        "source port",
    ),
}


def test_kb_says_nothing_about_hidden_causes(small_dataset: Path, kb_text: str) -> None:
    domain = json.loads((small_dataset / "manifest.json").read_text(encoding="utf-8"))["domain"]
    assert not [term for term in HIDDEN_TERMS[domain] if term.lower() in kb_text.lower()]


def test_dataset_tag_is_opaque(small_dataset: Path) -> None:
    tags = {e["dataset_tag"] for e in _jsonl(small_dataset / "raw" / "logs.jsonl")} - {None}
    assert tags and all(re.fullmatch(r"W-[0-9a-f]{4}", t) for t in tags)


def test_every_line_in_a_window_is_tagged_not_just_fault_lines(small_dataset: Path) -> None:
    logs = _jsonl(small_dataset / "raw" / "logs.jsonl")
    tagged = [e for e in logs if e["dataset_tag"]]
    assert sum(e["level"] == "INFO" for e in tagged) > len(tagged) / 2
