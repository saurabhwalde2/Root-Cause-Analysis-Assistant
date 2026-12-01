"""Performance report for one evaluation run, from what the runs recorded (no new model calls).

    uv run python -m rca.eval.perf --eval-run dev-20261128T182159Z-llm

Latency is split into model time, rate-limit waiting and everything else, per run and per
agent, with runs grouped by whether their model calls came from the cache. Retrieval time is
the duration of the search_kb tool calls. Writes reports/perf_<eval run>.md.
"""

import argparse
from collections import defaultdict
from pathlib import Path

from psycopg.rows import dict_row

from rca.config import get_settings
from rca.db.pool import connect
from rca.eval.metrics import mean, percentile

REPORTS_DIR = Path("reports")

RUNS_SQL = """
SELECT r.run_id::text AS run_id, r.incident_id, r.latency_ms, r.rate_limit_wait_ms,
       r.llm_calls, r.tokens_in, r.tokens_out, r.tokens_thinking,
       (SELECT count(*) FROM app.llm_calls c WHERE c.run_id = r.run_id AND c.cached) AS cached,
       (SELECT COALESCE(sum(c.latency_ms), 0) FROM app.llm_calls c
         WHERE c.run_id = r.run_id AND NOT c.cached) AS model_ms
FROM eval.results e JOIN app.analysis_runs r ON r.run_id = e.run_id
WHERE e.eval_run_id = %s
ORDER BY r.started_at
"""
STEPS_SQL = """
SELECT s.agent_name, s.duration_ms FROM eval.results e
JOIN app.agent_steps s ON s.run_id = e.run_id
WHERE e.eval_run_id = %s AND s.agent_name <> 'human_review'
"""
SEARCH_SQL = """
SELECT t.duration_ms FROM eval.results e
JOIN app.agent_steps s ON s.run_id = e.run_id
JOIN app.tool_calls t ON t.step_id = s.step_id
WHERE e.eval_run_id = %s AND t.tool_name = 'search_kb' AND t.error IS NULL
"""


def main() -> None:
    """Entry point: `python -m rca.eval.perf --eval-run <id>` writes reports/perf_*.md."""
    parser = argparse.ArgumentParser(description="performance report for one eval run")
    parser.add_argument("--eval-run", required=True)
    eval_run_id = parser.parse_args().eval_run
    with connect(get_settings(), "eval") as conn, conn.cursor(row_factory=dict_row) as cursor:
        runs = cursor.execute(RUNS_SQL, (eval_run_id,)).fetchall()
        steps = cursor.execute(STEPS_SQL, (eval_run_id,)).fetchall()
        searches = [row["duration_ms"] for row in cursor.execute(SEARCH_SQL, (eval_run_id,))]
    if not runs:
        raise SystemExit(f"no runs recorded for {eval_run_id}")
    REPORTS_DIR.mkdir(exist_ok=True)
    path = REPORTS_DIR / f"perf_{eval_run_id}.md"
    path.write_text(render(eval_run_id, runs, steps, searches), encoding="utf-8")
    print(path)


def render(eval_run_id: str, runs: list[dict], steps: list[dict], searches: list[int]) -> str:
    """The performance report as Markdown."""
    groups = {
        "all runs": runs,
        "model calls from the cache": [
            r for r in runs if r["cached"] and r["cached"] == r["llm_calls"]
        ],
        "no cache hits": [r for r in runs if not r["cached"]],
    }
    lines = [
        f"# Performance: {eval_run_id}",
        "",
        "Seconds per run. *Own time* is latency minus rate-limit wait (the number the target is "
        "set on); *model* is time spent in requests to Gemini.",
        "",
        "| Runs | n | Own time p50 / p95 | Model p50 | Rate-limit wait mean | Calls mean / max "
        "| Tokens in / out / thinking (mean) |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, group in groups.items():
        if group:
            lines.append(_row(name, group))
    by_agent: dict[str, list[float]] = defaultdict(list)
    for step in steps:
        by_agent[step["agent_name"]].append(step["duration_ms"] / 1000)
    lines += [
        "",
        "## Time per agent (seconds, all runs)",
        "",
        "Includes any rate-limit waiting inside the step.",
        "",
        "| Agent | Steps | Mean | p95 |",
        "|---|---|---|---|",
    ]
    for agent, durations in sorted(by_agent.items(), key=lambda item: -mean(item[1])):
        lines.append(
            f"| {agent} | {len(durations)} | {mean(durations):.2f} "
            f"| {percentile(durations, 0.95):.2f} |"
        )
    lines += [
        "",
        f"Retrieval (`search_kb`): {len(searches)} searches, p50 "
        f"{percentile(searches, 0.5):.0f} ms, p95 {percentile(searches, 0.95):.0f} ms.",
        "",
    ]
    return "\n".join(lines)


def _row(name: str, runs: list[dict]) -> str:
    """One table row of timings, calls and tokens for a group of runs."""
    own = [(r["latency_ms"] - r["rate_limit_wait_ms"]) / 1000 for r in runs]
    model = [r["model_ms"] / 1000 for r in runs]
    wait = [r["rate_limit_wait_ms"] / 1000 for r in runs]
    calls = [r["llm_calls"] for r in runs]
    tokens = (
        f"{mean([r['tokens_in'] for r in runs]):.0f} / {mean([r['tokens_out'] for r in runs]):.0f}"
        f" / {mean([r['tokens_thinking'] for r in runs]):.0f}"
    )
    return (
        f"| {name} | {len(runs)} | {percentile(own, 0.5):.1f} / {percentile(own, 0.95):.1f} "
        f"| {percentile(model, 0.5):.1f} | {mean(wait):.1f} | {mean(calls):.1f} / {max(calls)} "
        f"| {tokens} |"
    )


if __name__ == "__main__":
    main()
