"""Run the four core agents in sequence on a few incidents and print what each produced.

    uv run python scripts/try_agents.py INC-2041 INC-2353        # specific incidents
    uv run python scripts/try_agents.py --first 3 --no-llm        # deterministic path only

Uses the LLM only if GEMINI_API_KEY is set in .env (and --no-llm is not given).
"""

import argparse

from rca.config import get_settings
from rca.db.pool import connect
from rca.orchestration.sequential import run_sequential
from rca.services.deps import build_deps


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("incidents", nargs="*")
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()
    settings = get_settings()
    deps = build_deps(settings, use_llm=not args.no_llm)
    print(f"LLM: {'on' if deps.gateway else 'off (deterministic)'}")
    with connect(settings, "app") as conn:
        cols = ("incident_id", "title", "symptom", "severity", "reported_at", "affected_services")
        rows = conn.execute(
            "SELECT incident_id, title, symptom, severity, reported_at, affected_services "
            "FROM app.incidents ORDER BY reported_at"
        ).fetchall()
    incidents = [dict(zip(cols, r, strict=True)) for r in rows]
    if args.incidents:
        incidents = [i for i in incidents if i["incident_id"] in args.incidents]
    elif args.first:
        incidents = incidents[: args.first]
    for row in incidents:
        r = run_sequential(deps, row)
        c, k, rep = r.correlation, r.knowledge, r.report
        print(f"\n{row['incident_id']}  [{row['severity']}] {row['title']}")
        print(
            "  clusters: "
            + str([(x.service.value, x.error_code, x.count) for x in r.findings.clusters[:5]])
        )
        print(
            f"  correlation: origin={c.origin_service and c.origin_service.value} "
            f"share={c.origin_share} pattern={c.pattern} traces={c.traces_examined}"
        )
        print(
            f"  knowledge: codes={k.query_codes} relevant={k.relevant} top_cos={k.top_cosine} "
            f"origin_code={k.origin_code} known={k.origin_code_known} "
            f"top={[h.chunk_id for h in k.hits[:3]]}"
        )
        print(
            f"  report: {rep.root_cause_category.value} / "
            f"{rep.origin_service and rep.origin_service.value} "
            f"conf={rep.confidence} deterministic={rep.deterministic} llm_calls={r.llm_calls}"
        )
        print(f"  summary: {rep.summary[:160]}")


if __name__ == "__main__":
    main()
