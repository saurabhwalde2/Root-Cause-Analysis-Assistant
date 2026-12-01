"""Run the four core agents in sequence on a few incidents and print what each produced.

    uv run python scripts/try_agents.py INC-2041 INC-2353        # specific incidents
    uv run python scripts/try_agents.py --first 3 --no-llm        # deterministic path only

Uses the LLM only if GEMINI_API_KEY is set in .env (and --no-llm is not given).
"""

import argparse

from rca.config import get_settings
from rca.orchestration.sequential import SequentialResult, run_sequential
from rca.services.deps import build_deps


def main() -> None:
    """Run the four core agents on incidents and print what each produced."""
    parser = argparse.ArgumentParser()
    parser.add_argument("incidents", nargs="*", help="incident IDs (default: all)")
    parser.add_argument("--first", type=int, default=0, help="only the first N incidents")
    parser.add_argument("--no-llm", action="store_true", help="deterministic path only")
    args = parser.parse_args()

    with build_deps(get_settings(), use_llm=not args.no_llm) as deps:
        print(f"LLM: {'on' if deps.gateway else 'off (deterministic)'}")
        incidents = deps.repo.list_incidents()
        if args.incidents:
            incidents = [row for row in incidents if row["incident_id"] in args.incidents]
        elif args.first:
            incidents = incidents[: args.first]
        for summary_row in incidents:
            incident_row = deps.repo.get_incident(summary_row["incident_id"])
            _print_result(incident_row, run_sequential(deps, incident_row))


def _print_result(row: dict, result: SequentialResult) -> None:
    """Print one incident's clusters, origin, top hits and report."""
    correlation, knowledge, report = result.correlation, result.knowledge, result.report
    clusters = [
        (cluster.service.value, cluster.error_code, cluster.count)
        for cluster in result.findings.clusters[:5]
    ]
    origin = correlation.origin_service.value if correlation.origin_service else None
    report_origin = report.origin_service.value if report.origin_service else None
    print(f"\n{row['incident_id']}  [{row['severity']}] {row['title']}")
    print(f"  clusters: {clusters}")
    print(
        f"  correlation: origin={origin} share={correlation.origin_share} "
        f"pattern={correlation.pattern} traces={correlation.traces_examined}"
    )
    print(
        f"  knowledge: codes={knowledge.query_codes} relevant={knowledge.relevant} "
        f"top_cos={knowledge.top_cosine} origin_code={knowledge.origin_code} "
        f"known={knowledge.origin_code_known} top={[hit.chunk_id for hit in knowledge.hits[:3]]}"
    )
    print(
        f"  report: {report.root_cause_category.value} / {report_origin} "
        f"conf={report.confidence} deterministic={report.deterministic} "
        f"llm_calls={result.llm_calls}"
    )
    print(f"  summary: {report.summary[:160]}")


if __name__ == "__main__":
    main()
