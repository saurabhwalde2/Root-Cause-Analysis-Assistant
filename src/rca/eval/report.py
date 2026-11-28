"""Evaluation report: one Markdown file to read and one CSV row per incident.

The Markdown has the overall table (counts, 95 % intervals and targets from EVALUATION.md), a
per-difficulty table, a confusion summary, every failure with its evidence, and the cost and
latency figures. `render_markdown` is pure so it can be tested without a database.
"""

import csv
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from rca.eval.metrics import mean, percentile, wilson_interval
from rca.eval.scoring import IncidentResult

ANSWERED = ("known", "noisy", "cascading")
DIFFICULTIES = ("known", "noisy", "cascading", "ambiguous", "unknown")


@dataclass
class EvalMeta:
    eval_run_id: str
    split: str
    mode: str  # "LLM" or "no-LLM baseline"
    started_at: str
    commit: str
    models: str
    settings: dict[str, Any]
    llm_calls_sent: int = 0  # requests that reached the model (cache hits excluded)
    valid_first_try: int = 0
    repaired: int = 0
    stopped_early: str | None = None
    judge: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- formatting
def _rate(successes: int, total: int) -> str:
    if total == 0:
        return "n/a"
    low, high = wilson_interval(successes, total)
    return f"{successes}/{total} = {successes / total:.0%} ({low:.0%}–{high:.0%})"


def _number(value: float, digits: int = 2) -> str:
    return "n/a" if math.isnan(value) else f"{value:.{digits}f}"


def _count(results: list[IncidentResult], test: str) -> tuple[int, int]:
    return sum(bool(getattr(result, test)) for result in results), len(results)


# --------------------------------------------------------------------------- sections
def _overall(results: list[IncidentResult], meta: EvalMeta) -> list[str]:
    answered = [result for result in results if result.difficulty in ANSWERED]
    with_answer = [result for result in results if result.difficulty != "unknown"]
    unknown = [result for result in results if result.difficulty == "unknown"]
    cascading = [result for result in results if result.difficulty == "cascading"]
    named = [result for result in results if not result.abstained and result.succeeded]
    latencies_s = [(result.latency_ms - result.wait_ms) / 1000 for result in results]
    calls = [result.llm_calls for result in results]
    tokens = [result.tokens for result in results]
    review_on_unknown = sum(result.needs_review for result in unknown)
    first_try = _rate(meta.valid_first_try, meta.llm_calls_sent) if meta.llm_calls_sent else "n/a"
    after_repair = (
        _rate(meta.valid_first_try + meta.repaired, meta.llm_calls_sent)
        if meta.llm_calls_sent
        else "n/a"
    )

    rows = [
        ("Top-1 (strict)", _rate(*_count(answered, "top1")), "known + noisy + cascading", "≥ 70 %"),
        ("Top-3", _rate(*_count(with_answer, "top3")), "all but unknown", "≥ 85 %"),
        ("Origin accuracy", _rate(*_count(cascading, "origin_correct")), "cascading", "≥ 80 %"),
        ("Origin accuracy", _rate(*_count(results, "origin_correct")), "all", "reported"),
        ("Abstention", _rate(*_count(unknown, "abstained")), "unknown", "≥ 60 %"),
        (
            "False abstention",
            _rate(*_count(answered, "abstained")),
            "known + noisy + cascading",
            "≤ 15 %",
        ),
        ("Review on unknowns", _rate(review_on_unknown, len(unknown)), "unknown", "100 %"),
        (
            "Fix-action coverage",
            _number(mean([r.fix_coverage for r in with_answer])),
            "all but unknown",
            "≥ 0.70",
        ),
        (
            "Recall@5",
            _number(mean([r.recall_at_5 for r in results])),
            "cases with relevant docs",
            "≥ 0.80",
        ),
        (
            "MRR",
            _number(mean([r.reciprocal_rank for r in results])),
            "cases with relevant docs",
            "≥ 0.60",
        ),
        (
            "Citation validity (model output)",
            _number(mean([r.citation_validity for r in results])),
            "all",
            "1.00",
        ),
        (
            "Evidence presence",
            _rate(sum(bool(r.evidence) for r in named), len(named)),
            "named categories",
            "100 %",
        ),
        ("Run success", _rate(*_count(results, "succeeded")), "all", "≥ 95 %"),
        ("Schema valid, first try", first_try, "LLM requests", "≥ 90 %"),
        ("Schema valid after one repair", after_repair, "LLM requests", "100 %"),
        (
            "Latency p50 / p95 (s, excl. rate-limit wait)",
            f"{_number(percentile(latencies_s, 0.5), 1)} / "
            f"{_number(percentile(latencies_s, 0.95), 1)}",
            "all",
            "≤ 25 / ≤ 60",
        ),
        (
            "LLM calls per run, mean / max",
            f"{_number(mean(calls), 1)} / {max(calls, default=0)}",
            "all",
            "≤ 4 / ≤ 5",
        ),
        (
            "Tokens per run, mean / max",
            f"{_number(mean(tokens), 0)} / {max(tokens, default=0)}",
            "all",
            "≤ 25 000",
        ),
    ]
    lines = ["| Metric | Result | Over | Target |", "|---|---|---|---|"]
    lines += [f"| {name} | {value} | {scope} | {target} |" for name, value, scope, target in rows]
    return lines


def _by_difficulty(results: list[IncidentResult]) -> list[str]:
    lines = [
        "| Difficulty | n | Top-1 | Top-3 | Origin | Abstained | Review | Fix coverage "
        "| R@5 | MRR |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for difficulty in DIFFICULTIES:
        group = [result for result in results if result.difficulty == difficulty]
        if not group:
            continue
        top3 = "–" if difficulty == "unknown" else f"{sum(r.top3 for r in group)}/{len(group)}"
        fix = "–" if difficulty == "unknown" else _number(mean([r.fix_coverage for r in group]))
        lines.append(
            f"| {difficulty} | {len(group)} | {sum(r.top1 for r in group)}/{len(group)} | {top3} "
            f"| {sum(r.origin_correct for r in group)}/{len(group)} "
            f"| {sum(r.abstained for r in group)}/{len(group)} "
            f"| {sum(r.needs_review for r in group)}/{len(group)} "
            f"| {fix} "
            f"| {_number(mean([r.recall_at_5 for r in group]))} "
            f"| {_number(mean([r.reciprocal_rank for r in group]))} |"
        )
    return lines


def _confusion(results: list[IncidentResult]) -> list[str]:
    answers: dict[str, Counter] = defaultdict(Counter)
    for result in results:
        answers[result.true_category][result.predicted_category] += 1
    lines = ["| Truth | Answers |", "|---|---|"]
    for truth in sorted(answers):
        counts = ", ".join(
            f"{'**' + predicted + '**' if predicted == truth else predicted} × {count}"
            for predicted, count in answers[truth].most_common()
        )
        lines.append(f"| {truth} | {counts} |")
    return lines


def _failures(results: list[IncidentResult]) -> list[str]:
    failed = [result for result in results if not (result.top1 and result.origin_correct)]
    if not failed:
        return ["None: every incident got the right category and origin."]
    lines = []
    for result in failed:
        lines += [
            f"**{result.incident_id}** ({result.difficulty}, run `{result.run_id}`)",
            f"- category: expected {result.true_category}, got {result.predicted_category}"
            + (f" (alternatives: {', '.join(result.alternatives)})" if result.alternatives else ""),
            f"- origin: expected {result.true_origin}, got {result.predicted_origin}",
            f"- confidence {result.confidence:.2f}, status {result.status}"
            + (", deterministic report" if result.deterministic else "")
            + (f", error: {result.error}" if result.error else ""),
            f"- evidence: {', '.join(result.evidence) or 'none'}",
            f"- summary: {result.summary[:300]}",
            "",
        ]
    return lines


def _missed_actions(results: list[IncidentResult]) -> list[str]:
    missed = [result for result in results if result.missed_actions]
    if not missed:
        return ["None."]
    lines = [
        "Fix coverage is a keyword match, so paraphrases count as misses. Judge these by hand.",
        "",
        "| Incident | Expected action | Steps given |",
        "|---|---|---|",
    ]
    for result in missed:
        steps = " / ".join(result.fix_steps) or "none"
        for action in result.missed_actions:
            lines.append(f"| {result.incident_id} | {action} | {steps} |")
    return lines


def _incidents(results: list[IncidentResult]) -> list[str]:
    lines = [
        "| Incident | Difficulty | Expected | Answer | Origin | Conf. | Status "
        "| Latency s (wait) | Calls (cached) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        mark = "✓" if r.top1 else "✗"
        origin_mark = "✓" if r.origin_correct else "✗"
        lines.append(
            f"| {r.incident_id} | {r.difficulty} | {r.true_category} "
            f"| {r.predicted_category} {mark} "
            f"| {r.predicted_origin} {origin_mark} | {r.confidence:.2f} | {r.status} "
            f"| {r.latency_ms / 1000:.1f} ({r.wait_ms / 1000:.1f}) "
            f"| {r.llm_calls} ({r.cache_hits}) |"
        )
    return lines


def render_markdown(results: list[IncidentResult], meta: EvalMeta) -> str:
    settings = ", ".join(f"{key} = {value}" for key, value in meta.settings.items())
    deterministic = sum(result.deterministic for result in results)
    fallback = sum(result.used_fallback for result in results)
    lines = [
        f"# Evaluation: {meta.split} split, {meta.mode}",
        "",
        f"- Eval run: `{meta.eval_run_id}` · started {meta.started_at}",
        f"- Commit: `{meta.commit}` · models: {meta.models}",
        f"- Settings: {settings}",
        f"- Incidents: {len(results)} · deterministic reports: {deterministic} · runs that used "
        f"the fallback model: {fallback} · requests sent to the model: {meta.llm_calls_sent}",
    ]
    if meta.stopped_early:
        lines.append(f"- **Stopped early:** {meta.stopped_early}. Results are partial.")
    lines += [
        "- Rates are counts with a 95 % Wilson interval; with this few incidents one case moves a "
        "rate by several points. Synthetic data: an upper bound for real logs.",
        "",
        "## Overall",
        "",
        *_overall(results, meta),
        "",
        "## By difficulty",
        "",
        *_by_difficulty(results),
        "",
        "## Answers per true category",
        "",
        *_confusion(results),
        "",
        "## Failures (wrong category or wrong origin)",
        "",
        *_failures(results),
        "",
        "## Fix actions not matched automatically",
        "",
        *_missed_actions(results),
        "",
        "## Every incident",
        "",
        *_incidents(results),
        "",
    ]
    if meta.judge:
        lines += ["## LLM-judged sample", "", *[f"- {k}: {v}" for k, v in meta.judge.items()], ""]
    return "\n".join(lines)


def write_report(results: list[IncidentResult], meta: EvalMeta, out_dir: Path) -> Path:
    """Write `eval_<run id>.md` and `.csv` into `out_dir`; return the Markdown path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = out_dir / f"eval_{meta.eval_run_id}.md"
    markdown_path.write_text(render_markdown(results, meta), encoding="utf-8")
    rows = [asdict(result) for result in results]
    with (out_dir / f"eval_{meta.eval_run_id}.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["incident_id"])
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(value) for key, value in row.items()})
    return markdown_path


def _csv_value(value: Any) -> Any:
    return "; ".join(value) if isinstance(value, list) else value
