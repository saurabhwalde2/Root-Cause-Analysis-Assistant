"""Evaluation harness: run a split through the real service and score it against the labels.

    uv run rca-eval --split dev --limit 3        # smoke
    uv run rca-eval --split dev                  # tuning
    uv run rca-eval --split test                 # once, after freezing (clean commit only)
    uv run rca-eval --split test --no-llm        # the deterministic baseline
    uv run rca-eval --split it                   # the internal IT dataset
    uv run rca-eval --split it --repeat 3 --incidents INC-2788,INC-2115   # same answer each time?

Incidents run one at a time through `RCAService` (the same path as the API), in run mode
`eval`. A run that pauses for review is scored first, then approved automatically, recorded as
reviewer "rca-eval". Results go to eval.results and to reports/eval_<run id>.md / .csv.
Repeats run with the answer cache off, and each repeat has its own ID in eval.results.

This package is the only code that reads the eval schema, and it does so as rca_eval.
"""

import argparse
import math
import shutil
import subprocess  # only to read the git commit for the report
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from psycopg.rows import dict_row

from rca.config import Settings, get_settings
from rca.db.pool import connect
from rca.eval.judge import JudgeScore, judge_run, summarise
from rca.eval.metrics import list_price_usd
from rca.eval.report import EvalMeta, write_report
from rca.eval.scoring import IncidentResult, score_run
from rca.llm.gateway import LLMGateway
from rca.orchestration.graph import make_checkpointer
from rca.schemas.state import HumanReview
from rca.services.deps import build_deps, llm_configured
from rca.services.rca_service import RCAService

REPORTS_DIR = Path("reports")
REVIEWER = "rca-eval"


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-eval`: run a split, score it, store and write the report."""
    parser = argparse.ArgumentParser(prog="rca-eval", description=__doc__.split("\n")[0])
    parser.add_argument("--split", choices=("dev", "test", "it"), required=True)
    parser.add_argument("--limit", type=int, default=0, help="only the first N incidents")
    parser.add_argument("--no-llm", action="store_true", help="the deterministic baseline")
    parser.add_argument(
        "--allow-rerun", action="store_true", help="run the test split again with the LLM"
    )
    parser.add_argument(
        "--judge", type=int, default=0, metavar="N", help="LLM-judge a sample of N incidents"
    )
    parser.add_argument(
        "--repeat", type=int, default=1, metavar="N", help="run each incident N times, uncached"
    )
    parser.add_argument(
        "--incidents", default="", metavar="IDS", help="only these incidents, comma-separated"
    )
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be 1 or more")
    if args.repeat > 1 and args.split == "test":
        parser.error("the test split runs once: --repeat works on dev and it only")
    # Documents learned from fixed incidents may come from evaluation incidents and would
    # hand the answers back, so evaluation searches the curated knowledge base only.
    # The pause after failures is off too: it would score a run of evidence-only reports as the
    # model's. No backup provider either: the scores are Gemini's.
    settings = get_settings().model_copy(
        update={"rag_include_learned": False, "llm_pause_after_failures": 0, "llm_model_backup": ""}
    )
    if args.repeat > 1:  # a cached answer would make every repeat look the same
        settings = settings.model_copy(update={"llm_cache_enabled": False})
    use_llm = not args.no_llm
    if use_llm and not llm_configured(settings):
        raise SystemExit("the model is off (LLM_ENABLED or GEMINI_API_KEY); use --no-llm")

    commit = _commit()
    if args.split == "test" and use_llm:
        _guard_test_run(settings, commit, args.allow_rerun)

    labels, incidents = _load_split(settings, args.split)
    if args.incidents:
        incidents = _only(incidents, args.incidents)
    if args.limit:
        incidents = incidents[: args.limit]
    started = datetime.now(UTC)
    mode = "LLM" if use_llm else "no-LLM baseline"
    eval_run_id = f"{args.split}-{started:%Y%m%dT%H%M%SZ}-{'llm' if use_llm else 'nollm'}"
    times = f" x {args.repeat} repeats" if args.repeat > 1 else ""
    print(f"{eval_run_id}: {len(incidents)} incidents{times}, {mode}, commit {commit}")

    judge_count = args.judge if use_llm else 0
    outcome = _run_all(settings, incidents, labels, use_llm, judge_count, args.repeat)
    results = outcome.results
    _add_costs(settings, results)
    first = [result for result in results if result.repeat == 1]
    stats = _llm_call_stats(settings, [result.run_id for result in first])
    meta = EvalMeta(
        eval_run_id=eval_run_id,
        split=args.split,
        mode=mode,
        started_at=f"{started:%Y-%m-%d %H:%M} UTC",
        commit=commit,
        models=f"{settings.llm_model_default} (fallback {settings.llm_model_fallback})"
        if use_llm
        else "none",
        settings=_settings_snapshot(settings),
        llm_calls_sent=stats.sent,
        llm_requests=stats.answered,
        valid_first_try=stats.first_try,
        repaired=stats.repaired,
        stopped_early=outcome.stopped,
        judge=summarise(outcome.judge_scores) if args.judge and use_llm else {},
    )
    for repeat in range(1, args.repeat + 1):
        group = [result for result in results if result.repeat == repeat]
        _store_results(settings, _repeat_id(eval_run_id, repeat), group)
    path = write_report(results, meta, REPORTS_DIR)
    top1 = [result.top1 for result in first if result.difficulty != "unknown"]
    print(f"top-1 {sum(top1)}/{len(top1)} (excluding unknown) · report: {path}")


# --------------------------------------------------------------------------- running
@dataclass
class _Outcome:
    """Results so far, why the run stopped early if it did, and judge scores."""

    results: list[IncidentResult] = field(default_factory=list)
    stopped: str | None = None
    judge_scores: list[JudgeScore] = field(default_factory=list)


def _run_all(
    settings: Settings,
    incidents: list[dict],
    labels: dict[str, dict],
    use_llm: bool,
    judge_count: int,
    repeats: int = 1,
) -> _Outcome:
    """Run each incident in turn; stop early (keeping what ran) if the daily quota runs low.

    An incident's repeats run one after another, so an early stop leaves whole groups behind.
    Then, if asked, judge an evenly spread sample of the runs (one model call each).
    """
    outcome = _Outcome()
    with build_deps(settings, use_llm=use_llm) as deps:
        checkpoint_pool, saver = make_checkpointer(settings)
        service = RCAService(deps, saver, workers=1, default_run_mode="eval")
        try:
            planned = [(inc, repeat) for inc in incidents for repeat in range(1, repeats + 1)]
            for number, (incident, repeat) in enumerate(planned, start=1):
                if use_llm and _requests_left(service) < settings.llm_max_calls_per_run:
                    outcome.stopped = f"daily LLM quota nearly used up after {number - 1} runs"
                    break
                run_id = service.start_run(incident["incident_id"], wait=True)
                run = service.get_run(run_id)
                result = score_run(run, labels[incident["incident_id"]])
                result.repeat = repeat
                outcome.results.append(result)
                if run["status"] == "awaiting_review":
                    service.review(run_id, _auto_approval())
                print(
                    f"  {number:2}/{len(planned)} {result.incident_id} {result.difficulty:9} "
                    f"{result.predicted_category:20} {'ok ' if result.top1 else 'MISS'} "
                    f"origin {'ok' if result.origin_correct else 'MISS'} "
                    f"{result.latency_ms / 1000:5.1f} s",
                    flush=True,
                )
            if judge_count and deps.gateway:
                first = [result for result in outcome.results if result.repeat == 1]
                try:
                    outcome.judge_scores = _judge_sample(
                        deps.gateway, service, first, labels, judge_count
                    )
                except Exception as exc:  # the judge is optional: keep the results
                    print(f"  judge skipped: {type(exc).__name__}: {exc}")
        finally:
            service.shutdown()
            checkpoint_pool.close()
    return outcome


def _judge_sample(
    gateway: LLMGateway,
    service: RCAService,
    results: list[IncidentResult],
    labels: dict[str, dict],
    count: int,
) -> list[JudgeScore]:
    """Judge every k-th result so the sample spans the split's difficulties."""
    step = max(1, len(results) // count)
    sample = results[::step][:count]
    scores = []
    for result in sample:
        if _requests_left(service) < 2:  # one call, plus a possible repair
            break
        score = judge_run(gateway, service.get_run(result.run_id), labels[result.incident_id])
        if score:
            scores.append(score)
    return scores


def _requests_left(service: RCAService) -> int:
    """Model requests left today on the model with the fewest left."""
    return min(service.quota()["left"].values(), default=0)


def _auto_approval() -> HumanReview:
    """The review the harness records so paused runs can finish."""
    return HumanReview(
        decision="approved",
        reviewer=REVIEWER,
        comments="Approved automatically by the evaluation harness; scored before approval.",
    )


# --------------------------------------------------------------------------- eval schema
def _load_split(settings: Settings, split: str) -> tuple[dict[str, dict], list[dict]]:
    """Labels for the split, and its incidents in reported order (as rca_eval)."""
    with connect(settings, "eval") as conn, conn.cursor(row_factory=dict_row) as cursor:
        labels = {
            row["incident_id"]: row
            for row in cursor.execute(
                "SELECT incident_id, difficulty, root_cause_category, acceptable_categories, "
                "origin_service, key_fix_actions, relevant_doc_ids FROM eval.ground_truth "
                "WHERE split = %s",
                (split,),
            ).fetchall()
        }
        incidents = cursor.execute(
            "SELECT incident_id FROM app.incidents WHERE incident_id = ANY(%s) "
            "ORDER BY reported_at",
            (list(labels),),
        ).fetchall()
    return labels, incidents


def _only(incidents: list[dict], wanted: str) -> list[dict]:
    """The incidents named in a comma-separated list; exits if one is not in the split."""
    ids = {part.strip() for part in wanted.split(",") if part.strip()}
    missing = ids - {incident["incident_id"] for incident in incidents}
    if missing or not ids:
        sys.exit(f"rca-eval: not in this split: {', '.join(sorted(missing)) or 'no IDs given'}")
    return [incident for incident in incidents if incident["incident_id"] in ids]


def _repeat_id(eval_run_id: str, repeat: int) -> str:
    """The eval.results ID of one repeat: `it-<time>-llm`, then `it-<time>-r2-llm`."""
    if repeat == 1:
        return eval_run_id
    start, mode = eval_run_id.rsplit("-", 1)
    return f"{start}-r{repeat}-{mode}"


def _store_results(settings: Settings, eval_run_id: str, results: list[IncidentResult]) -> None:
    """Insert one eval.results row per incident."""
    rows = [
        (
            eval_run_id,
            result.incident_id,
            result.run_id,
            result.top1,
            result.top3,
            result.origin_correct,
            result.abstained,
            _finite(result.recall_at_5),
            _finite(result.reciprocal_rank),
            _finite(result.citation_validity),
            _finite(result.fix_coverage),
            result.latency_ms,
            result.llm_calls,
            result.tokens,
        )
        for result in results
    ]
    with connect(settings, "eval", autocommit=True) as conn, conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO eval.results (eval_run_id, incident_id, run_id, top1_correct, "
            "top3_correct, origin_correct, abstained, recall_at_5, mrr, citation_valid_rate, "
            "fix_coverage, latency_ms, llm_calls, tokens) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            rows,
        )


def _add_costs(settings: Settings, results: list[IncidentResult]) -> None:
    """Set each result's cost from the tokens of its model requests (0 without any)."""
    if not results:
        return
    with connect(settings, "eval") as conn:
        rows = conn.execute(
            "SELECT run_id::text, model, sum(tokens_in), sum(tokens_out), sum(tokens_thinking) "
            "FROM app.llm_calls WHERE run_id = ANY(%s::uuid[]) AND NOT cached GROUP BY 1, 2",
            ([result.run_id for result in results],),
        ).fetchall()
    costs: dict[str, float] = {}
    for run_id, model, *tokens in rows:
        costs[run_id] = costs.get(run_id, 0.0) + list_price_usd(model, *map(int, tokens))
    for result in results:
        result.cost_usd = costs.get(result.run_id, 0.0)


@dataclass
class _CallStats:
    """Schema outcomes of a set of runs, counted per logical request."""

    sent: int = 0  # every request that reached the model, failed attempts and repairs included
    answered: int = 0  # logical requests (not repairs) whose answer was checked against the schema
    first_try: int = 0  # of those, valid on the first answer
    repaired: int = 0  # repairs that produced a valid answer (at most one per logical request)


def _llm_call_stats(settings: Settings, run_ids: list[str]) -> _CallStats:
    """Schema outcomes per logical request in these runs, and the physical request count.

    A repaired request leaves two rows: the first answer (invalid) and the repair (task ending in
    ".repair"). Counting per row would count the repair as a valid first try.
    """
    if not run_ids:
        return _CallStats()
    with connect(settings, "eval") as conn:
        row = conn.execute(
            "SELECT count(*),"
            " count(*) FILTER (WHERE valid_first_try IS NOT NULL AND right(task, 7) <> '.repair'),"
            " count(*) FILTER (WHERE valid_first_try AND right(task, 7) <> '.repair'),"
            " count(*) FILTER (WHERE valid_first_try AND right(task, 7) = '.repair')"
            " FROM app.llm_calls WHERE run_id = ANY(%s::uuid[]) AND NOT cached",
            (run_ids,),
        ).fetchone()
    return _CallStats(*row)


def _guard_test_run(settings: Settings, commit: str, allow_rerun: bool) -> None:
    """The test split runs once, from a clean commit. Refuse otherwise."""
    if commit.endswith("+dirty") or commit == "unknown":
        sys.exit("rca-eval: the test split needs a clean, committed tree (freeze first)")
    with connect(settings, "eval") as conn:
        earlier = conn.execute(
            "SELECT DISTINCT eval_run_id FROM eval.results WHERE eval_run_id LIKE 'test-%-llm'"
        ).fetchall()
    if earlier and not allow_rerun:
        names = ", ".join(row[0] for row in earlier)
        sys.exit(f"rca-eval: the test split already ran ({names}); pass --allow-rerun to repeat")


# --------------------------------------------------------------------------- report details
def _settings_snapshot(settings: Settings) -> dict[str, object]:
    """The settings that shape the result, printed in the report."""
    return {
        "tau": settings.rag_relevance_threshold,
        "rrf_k": settings.rrf_k,
        "top_k": settings.rag_top_k,
        "code_boost": settings.rrf_code_boost,
        "review_confidence": settings.review_confidence,
        "max_calls": settings.llm_max_calls_per_run,
        "thinking": "solution medium, others low",
        "cache": settings.llm_cache_enabled,
    }


def _commit() -> str:
    """The short commit hash, with "+dirty" for uncommitted changes; "unknown" without git."""
    git = shutil.which("git")
    if git is None:  # e.g. inside the Docker image
        return "unknown"
    try:
        head = subprocess.run(  # noqa: S603 - fixed arguments, no user input
            [git, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(  # noqa: S603 - fixed arguments
            [git, "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{head}+dirty" if dirty else head


def _finite(value: float) -> float | None:
    """The value, or None for NaN (stored as NULL)."""
    return None if math.isnan(value) else value  # NaN is stored as NULL


if __name__ == "__main__":
    main()
