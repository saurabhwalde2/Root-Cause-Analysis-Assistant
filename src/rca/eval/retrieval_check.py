"""Retrieval quality and the deterministic baseline on one split, without spending LLM quota.

    uv run python -m rca.eval.retrieval_check --split dev

Runs log analysis -> correlation -> knowledge search -> deterministic report for each incident
of the split and compares with eval.ground_truth (read with the rca_eval role; this package is
the only code allowed to). Prints Recall@5, MRR, origin and baseline-category accuracy, and the
top cosine of known vs unknown cases (the numbers tau is tuned from).
"""

import argparse

from rca.config import get_settings
from rca.db.pool import connect
from rca.eval.metrics import mean, recall_at_k, reciprocal_rank
from rca.orchestration.sequential import run_sequential
from rca.services.deps import build_deps

COLS = ("incident_id", "title", "symptom", "severity", "reported_at", "affected_services")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=("dev", "test"), default="dev")
    args = ap.parse_args()
    s = get_settings()
    with connect(s, "eval") as conn:
        truth = {
            r[0]: r
            for r in conn.execute(
                "SELECT incident_id, difficulty, root_cause_category, origin_service, "
                "relevant_doc_ids FROM eval.ground_truth WHERE split = %s ORDER BY incident_id",
                (args.split,),
            ).fetchall()
        }
        rows = conn.execute(
            "SELECT incident_id, title, symptom, severity, reported_at, affected_services "
            "FROM app.incidents WHERE incident_id = ANY(%s)",
            (list(truth),),
        ).fetchall()
    deps = build_deps(s, use_llm=False)
    recalls, rrs, origin_ok, cat_ok, cos_known, cos_unknown = [], [], [], [], [], []
    print(f"{'incident':10} {'difficulty':10} {'truth':22} {'baseline':22} origin  R@5   RR    cos")
    for row in sorted(rows, key=lambda r: r[4]):
        inc = dict(zip(COLS, row, strict=True))
        _, diff, cat, origin, relevant = truth[inc["incident_id"]]
        r = run_sequential(deps, inc, run_mode="eval")
        docs = [h.doc_id for h in r.knowledge.hits]
        rec, rr = recall_at_k(docs, relevant), reciprocal_rank(docs, relevant)
        o_ok = (r.correlation.origin_service and r.correlation.origin_service.value) == origin
        c_ok = r.report.root_cause_category.value == cat
        recalls.append(rec)
        rrs.append(rr)
        origin_ok.append(o_ok)
        cat_ok.append(c_ok)
        (cos_unknown if diff == "unknown" else cos_known).append(r.knowledge.top_cosine)
        print(
            f"{inc['incident_id']:10} {diff:10} {cat:22} {r.report.root_cause_category.value:22} "
            f"{'ok ' if o_ok else 'MISS'}    {rec:.2f}  {rr:.2f}  {r.knowledge.top_cosine:.3f}"
        )
    n = len(rows)
    print(
        f"\n{args.split}: n={n}  Recall@5={mean(recalls):.2f}  MRR={mean(rrs):.2f}  "
        f"origin={sum(origin_ok)}/{n}  baseline category={sum(cat_ok)}/{n}"
    )
    print(
        f"top cosine: known min={min(cos_known):.3f} mean={mean(cos_known):.3f}; "
        f"unknown max={max(cos_unknown, default=0):.3f} mean={mean(cos_unknown):.3f}"
    )


if __name__ == "__main__":
    main()
