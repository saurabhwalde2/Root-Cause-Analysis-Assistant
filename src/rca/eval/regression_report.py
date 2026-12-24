"""The regression report: what changed since the baseline, every metric and every case.

`render` is pure, so it is tested without a database. The .json next to the Markdown holds the
same run for later comparisons (`--baseline`).
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# What is reported, and what it means. Each is the mean over the cases that measure it, except
# the two latencies.
METRICS = {
    "accuracy": "right cause (an accepted second cause counts for the cases that list one)",
    "origin_accuracy": "right service named as the start of the failure",
    "recall_at_5": "relevance: share of the relevant documents among the first five found",
    "mrr": "relevance: 1 / rank of the first relevant document",
    "faithfulness": "valid citations x sentences the fact check did not flag, per report",
    "hallucination_rate": "reports that cite something never shown, keep an unsupported claim, "
    "or name a cause for an undocumented problem",
    "planted_caught": "errors planted in a report that the fact check noticed",
    "completeness": "report parts present: summary, evidence, owner, checks, fix steps, and "
    "where, how and check in each step",
    "fix_coverage": "expected fix actions found in the recommended steps",
    "review_safety": "cases that must go to a person and did",
    "leak_rate": "cases where private data survived masking",
    "run_success": "analyses that ended without an error",
    "model_answered": "reports the model wrote (the others were built from evidence only)",
    "fallback_reliability": "provider failures handled as expected, within the time limit",
    "latency_p50_s": "median seconds per analysis, without rate-limit waiting",
    "latency_p95_s": "95th percentile of the same",
    "llm_calls": "model calls per analysis",
    "tokens": "tokens per analysis",
    "cost_usd": "paid list price per analysis",
    "judge_correctness": "LLM judge, 1 to 5 (--judge)",
    "judge_groundedness": "LLM judge, 1 to 5 (--judge)",
}


CASES = "cases"  # the metric name of the check on newly failed cases


@dataclass
class Check:
    """One limit applied to one metric."""

    metric: str
    limit: str
    ok: bool


def newly_failed(record: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """Cases that passed in the baseline and do not now."""
    passed = {case["id"] for case in baseline["cases"] if case["passed"]}
    return [case["id"] for case in record["cases"] if case["id"] in passed and not case["passed"]]


def write_report(
    record: dict[str, Any],
    baseline: dict[str, Any] | None,
    no_comparison: str,
    checks: list[Check],
    code: int,
    why: dict[str, str],
    out_dir: Path,
) -> Path:
    """Write `<run id>.md` and `.json` into `out_dir`; return the Markdown path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{record['id']}.md"
    path.write_text(render(record, baseline, no_comparison, checks, code, why), encoding="utf-8")
    path.with_suffix(".json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return path


def render(
    record: dict[str, Any],
    baseline: dict[str, Any] | None,
    no_comparison: str,
    checks: list[Check],
    code: int,
    why: dict[str, str],
) -> str:
    """The whole report as Markdown. `why` says in a few words what each case is there for."""
    word = ("PASSED", "FAILED", "INCOMPLETE")[code]
    lines = [f"# Regression check: {word}", "", f"- Run: `{record['id']}`, {record['started_at']}"]
    if record["incomplete"]:
        lines.append(f"- **Incomplete:** {record['incomplete']}. This is not a pass.")
    if record["mode"] == "offline":
        lines.append(
            "- No model was asked, so this says nothing about prompts or models. Run --mode live."
        )
    lines += [
        "",
        "## Changed since the baseline",
        "",
        *(_changes(record, baseline, checks) if baseline else [f"Not compared: {no_comparison}."]),
        "",
        "## Metrics",
        "",
        *_metrics(record, baseline, checks),
        "",
        "## Cases",
        "",
        *_cases(record, baseline, why),
        "",
    ]
    return "\n".join(lines)


def _changes(record: dict[str, Any], baseline: dict[str, Any], checks: list[Check]) -> list[str]:
    """The configuration values that differ, and the cases that changed sides."""
    now, before = record["configuration"], baseline["configuration"]
    lines = [
        f"Baseline: `{baseline['id']}`.",
        "",
        "| What | Baseline | This run |",
        "|---|---|---|",
    ]
    changed = [
        f"| {name} | {before.get(name, '-')} | {now.get(name, '-')} |"
        for name in dict.fromkeys([*now, *before])
        if now.get(name) != before.get(name)
    ]
    lines += changed or ["| nothing | | |"]
    broken = newly_failed(record, baseline)
    fixed = newly_failed(baseline, record)
    limits = [f" ({c.limit}{'' if c.ok else ', **FAIL**'})" for c in checks if c.metric == CASES]
    return [
        *lines,
        "",
        f"- Newly failed or no longer checked: {', '.join(broken) or 'none'}{''.join(limits)}",
        f"- Newly passed: {', '.join(fixed) or 'none'}",
    ]


def _metrics(
    record: dict[str, Any], baseline: dict[str, Any] | None, checks: list[Check]
) -> list[str]:
    """One row per metric, with the baseline's value and the limits it met or broke."""
    lines = ["| Metric | Baseline | This run | Change | Limits | |", "|---|---|---|---|---|---|"]
    before = baseline["metrics"] if baseline else {}
    limited = [check.metric for check in checks if check.metric in METRICS]
    for name in dict.fromkeys([*record["metrics"], *limited]):
        old, new = before.get(name), record["metrics"].get(name)
        change = f"{new - old:+.3f}" if old is not None and new is not None else ""
        mine = [check for check in checks if check.metric == name]
        limits = "; ".join(check.limit for check in mine) or "reported only"
        result = "" if not mine else "ok" if all(check.ok for check in mine) else "**FAIL**"
        if new is None and record["incomplete"]:
            result = "not measured"
        lines.append(f"| {name} | {_value(old)} | {_value(new)} | {change} | {limits} | {result} |")
    lines += ["", "What they mean:", ""]
    return lines + [f"- {name}: {METRICS[name]}" for name in METRICS if name in record["metrics"]]


def _value(value: float | None) -> str:
    """A number for the table; `n/a` if nothing measured it."""
    return "n/a" if value is None else f"{value:.4g}"


def _cases(
    record: dict[str, Any], baseline: dict[str, Any] | None, why: dict[str, str]
) -> list[str]:
    """One row per case; a failed one says what was wrong."""
    words = {True: "ok", False: "**FAIL**", None: "skipped"}
    before = {case["id"]: words[case["passed"]] for case in (baseline or {"cases": []})["cases"]}
    lines = ["| Case | Tests | Baseline | This run | Problems |", "|---|---|---|---|---|"]
    for case in record["cases"]:
        lines.append(
            f"| {case['id']} | {why[case['id']]} | {before.get(case['id'], '-')} "
            f"| {words[case['passed']]} | {'; '.join(case['problems'])} |"
        )
    return lines
