"""Evaluation report: one Markdown file to read and one CSV row per run.

The Markdown has the overall table (counts, 95 % intervals and targets from EVALUATION.md), a
per-difficulty table, how far repeats agree (if there were any), a confusion summary, a
calibration table, every failure with its evidence, and the cost and latency figures.
`render_markdown` is pure so it can be tested without a database.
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
CONFIDENCE_BUCKETS = ((0.0, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 0.9), (0.9, 1.01))


@dataclass
class EvalMeta:
    """What the report says about the run itself: split, commit, model, settings."""

    eval_run_id: str
    split: str
    mode: str  # "LLM" or "no-LLM baseline"
    started_at: str
    commit: str
    models: str
    settings: dict[str, Any]
    llm_calls_sent: int = 0  # physical requests: failed attempts and repairs included
    llm_requests: int = 0  # logical requests that got an answer (repairs and cache hits excluded)
    valid_first_try: int = 0  # of llm_requests, answered validly the first time
    repaired: int = 0  # of llm_requests, invalid at first and fixed by the one repair
    stopped_early: str | None = None
    judge: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- formatting
def _rate(successes: int, total: int) -> str:
    """`k/n = p%` with its 95 % Wilson interval, or n/a for no cases."""
    if total == 0:
        return "n/a"
    low, high = wilson_interval(successes, total)
    return f"{successes}/{total} = {successes / total:.0%} ({low:.0%}–{high:.0%})"


def _number(value: float, digits: int = 2) -> str:
    """A number to `digits` places, or n/a for NaN."""
    return "n/a" if math.isnan(value) else f"{value:.{digits}f}"


def _count(results: list[IncidentResult], test: str) -> tuple[int, int]:
    """(how many results have `test` set, how many results)."""
    return sum(bool(getattr(result, test)) for result in results), len(results)


# --------------------------------------------------------------------------- sections
def _overall(results: list[IncidentResult], meta: EvalMeta) -> list[str]:
    """The overall table: every metric with its scope and target."""
    answered = [result for result in results if result.difficulty in ANSWERED]
    with_answer = [result for result in results if result.difficulty != "unknown"]
    unknown = [result for result in results if result.difficulty == "unknown"]
    cascading = [result for result in results if result.difficulty == "cascading"]
    named = [result for result in results if not result.abstained and result.succeeded]
    latencies_s = [(result.latency_ms - result.wait_ms) / 1000 for result in results]
    calls = [result.llm_calls for result in results]
    tokens = [result.tokens for result in results]
    costs = [result.cost_usd for result in results if not math.isnan(result.cost_usd)]
    review_on_unknown = sum(result.needs_review for result in unknown)
    first_try = _rate(meta.valid_first_try, meta.llm_requests)
    after_repair = _rate(meta.valid_first_try + meta.repaired, meta.llm_requests)
    checked = [r.unsupported_claims for r in results if r.unsupported_claims is not None]
    unsupported = f"{_number(mean(checked))} ({len(checked)} reports)" if checked else "n/a"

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
        (
            "Unsupported claims per report",
            unsupported,
            "reports the verifier's LLM checked",
            "≤ 0.2",
        ),
        ("Run success", _rate(*_count(results, "succeeded")), "all", "≥ 95 %"),
        ("Schema valid, first try", first_try, "logical LLM requests", "≥ 90 %"),
        ("Schema valid after one repair", after_repair, "logical LLM requests", "100 %"),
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
            "≤ 18 000",
        ),
        (
            "Cost per run at paid list price, mean / max (USD)",
            f"{_number(mean(costs), 4)} / {_number(max(costs, default=math.nan), 4)}"
            f" ({len(costs)} runs)",
            "runs whose models have a listed price",
            "reported",
        ),
    ]
    lines = ["| Metric | Result | Over | Target |", "|---|---|---|---|"]
    lines += [f"| {name} | {value} | {scope} | {target} |" for name, value, scope, target in rows]
    return lines


def _by_difficulty(results: list[IncidentResult]) -> list[str]:
    """The per-difficulty table."""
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


def _repeats(results: list[IncidentResult]) -> list[str]:
    """How often repeats of the same incident agree, and the incidents where they don't."""
    by_incident: dict[str, list[IncidentResult]] = defaultdict(list)
    for result in results:
        by_incident[result.incident_id].append(result)
    groups = [group for group in by_incident.values() if len(group) > 1]
    if not groups:
        return ["No incident ran more than once."]

    def agree(name: str) -> str:
        """The share of incidents whose repeats all have the same value of `name`."""
        same = sum(len({getattr(result, name) for result in group}) == 1 for group in groups)
        return _rate(same, len(groups))

    spreads = [max(r.confidence for r in g) - min(r.confidence for r in g) for g in groups]
    lines = [
        f"{len(groups)} incidents ran more than once, {sum(map(len, groups))} runs in total.",
        "",
        "| Measure | Result |",
        "|---|---|",
        f"| Same category every time | {agree('predicted_category')} |",
        f"| Same origin every time | {agree('predicted_origin')} |",
        f"| Same review decision every time | {agree('needs_review')} |",
        f"| Right category every time | "
        f"{_rate(sum(all(r.top1 for r in g) for g in groups), len(groups))} |",
        f"| Confidence, highest minus lowest, mean / max | "
        f"{_number(mean(spreads))} / {_number(max(spreads))} |",
        "",
    ]
    varying = [
        group
        for group in groups
        if len({(r.predicted_category, r.predicted_origin, r.needs_review) for r in group}) > 1
    ]
    if not varying:
        return [*lines, "No incident changed its category, origin or review decision."]
    lines += ["| Incident | Expected | Each repeat |", "|---|---|---|"]
    for group in varying:
        answers = "; ".join(
            f"{r.predicted_category} from {r.predicted_origin}, {r.confidence:.2f}, {r.status}"
            for r in group
        )
        lines.append(f"| {group[0].incident_id} | {group[0].true_category} | {answers} |")
    return lines


def _confusion(results: list[IncidentResult]) -> list[str]:
    """Which categories were answered for each true category."""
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


def _calibration(results: list[IncidentResult]) -> list[str]:
    """Observed top-1 accuracy per confidence bucket (UNKNOWN counts as right on unknowns)."""
    lines = [
        "Confidence is the final value after the caps. A well-calibrated bucket's accuracy is "
        "close to its mean confidence; with this few incidents, read the counts, not the rates.",
        "",
        "| Confidence | n | Right (top-1) | Mean confidence | Sent to review |",
        "|---|---|---|---|---|",
    ]
    for low, high in CONFIDENCE_BUCKETS:
        group = [r for r in results if r.succeeded and low <= r.confidence < high]
        label = f"{low:.1f}–{min(high, 1.0):.1f}"
        if not group:
            lines.append(f"| {label} | 0 | – | – | – |")
            continue
        lines.append(
            f"| {label} | {len(group)} | {sum(r.top1 for r in group)}/{len(group)} "
            f"| {mean([r.confidence for r in group]):.2f} "
            f"| {sum(r.needs_review for r in group)}/{len(group)} |"
        )
    return lines


def _failures(results: list[IncidentResult]) -> list[str]:
    """Every wrong category or origin, with the evidence the run used."""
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
    """Expected fix actions the keyword match did not find, for a hand check."""
    missed = [result for result in results if result.missed_actions]
    if not missed:
        return ["None."]
    lines = [
        "Fix coverage is a keyword match over each step's action, where and how, so paraphrases"
        " count as misses. Only the actions are listed here. Judge these by hand.",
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
    """One row per incident: answer, confidence, status, time and calls."""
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
    """The whole evaluation report as Markdown.

    Repeats of an incident are not independent cases, so every section but "Repeat runs" covers
    the first repeat only; counting them all would make the intervals look too narrow.
    """
    every_run = results
    results = [result for result in every_run if result.repeat == 1]
    repeated = len(every_run) > len(results)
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
        f"the fallback model: {fallback} · requests sent to the model: {meta.llm_calls_sent} "
        f"(for {meta.llm_requests} answered logical requests)",
    ]
    if repeated:
        lines.append(
            f"- Repeats: {len(every_run)} runs with the answer cache off. Every section but "
            '"Repeat runs" covers the first run of each incident.'
        )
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
        *(["## Repeat runs", "", *_repeats(every_run), ""] if repeated else []),
        "## Answers per true category",
        "",
        *_confusion(results),
        "",
        "## Calibration",
        "",
        *_calibration(results),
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
    """A value as a CSV cell (lists joined with '; ')."""
    return "; ".join(value) if isinstance(value, list) else value
