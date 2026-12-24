"""Retrieval quality and the no-LLM baseline on one split, without spending LLM quota.

    uv run python -m rca.eval.retrieval_check --split dev

For each incident of the split, runs log analysis -> correlation -> knowledge search ->
deterministic report, and compares the result with eval.ground_truth. This package is the only
code allowed to read the eval schema (using the rca_eval role). Prints Recall@5, MRR, origin and
baseline-category accuracy, and the top cosine of known vs unknown cases (what tau is tuned on).
"""

import argparse
from dataclasses import dataclass

from psycopg.rows import dict_row

from rca.config import get_settings
from rca.db.pool import connect
from rca.eval.metrics import mean, recall_at_k, reciprocal_rank
from rca.orchestration.sequential import run_sequential
from rca.services.deps import Deps, build_deps


@dataclass
class IncidentCheck:
    """One incident's retrieval scores and baseline answer."""

    incident_id: str
    difficulty: str
    true_category: str
    baseline_category: str
    origin_correct: bool
    recall_at_5: float
    reciprocal_rank: float
    top_cosine: float

    @property
    def category_correct(self) -> bool:
        """True if the baseline named the labelled category."""
        return self.baseline_category == self.true_category


def main() -> None:
    """Entry point: retrieval and baseline numbers for one split, no model calls."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("dev", "test", "it"), default="dev")
    split = parser.parse_args().split
    # Documents learned from fixed incidents may come from evaluation incidents and would
    # hand the answers back, so evaluation searches the curated knowledge base only.
    settings = get_settings().model_copy(update={"rag_include_learned": False})

    with connect(settings, "eval") as conn, conn.cursor(row_factory=dict_row) as cursor:
        labels = {
            row["incident_id"]: row
            for row in cursor.execute(
                "SELECT incident_id, difficulty, root_cause_category, origin_service, "
                "relevant_doc_ids FROM eval.ground_truth WHERE split = %s",
                (split,),
            ).fetchall()
        }
        incidents = cursor.execute(
            "SELECT incident_id, title, symptom, severity, reported_at, affected_services "
            "FROM app.incidents WHERE incident_id = ANY(%s) ORDER BY reported_at",
            (list(labels),),
        ).fetchall()

    with build_deps(settings, use_llm=False) as deps:
        checks = [_check(deps, incident, labels[incident["incident_id"]]) for incident in incidents]
    _print_report(split, checks)


def _check(deps: Deps, incident: dict, label: dict) -> IncidentCheck:
    """Run the sequential agents without the model on one incident and score them."""
    result = run_sequential(deps, incident, run_mode="eval")
    retrieved_docs = [hit.doc_id for hit in result.knowledge.hits]
    found_origin = result.correlation.origin_service
    return IncidentCheck(
        incident_id=incident["incident_id"],
        difficulty=label["difficulty"],
        true_category=label["root_cause_category"],
        baseline_category=result.report.root_cause_category.value,
        origin_correct=(found_origin.value if found_origin else None) == label["origin_service"],
        recall_at_5=recall_at_k(retrieved_docs, label["relevant_doc_ids"]),
        reciprocal_rank=reciprocal_rank(retrieved_docs, label["relevant_doc_ids"]),
        top_cosine=result.knowledge.top_cosine,
    )


def _print_report(split: str, checks: list[IncidentCheck]) -> None:
    """Print one line per incident and the totals."""
    header = f"{'incident':10} {'difficulty':10} {'truth':22} {'baseline':22} origin  R@5   RR"
    print(header + "    cos")
    for check in checks:
        print(
            f"{check.incident_id:10} {check.difficulty:10} {check.true_category:22} "
            f"{check.baseline_category:22} {'ok ' if check.origin_correct else 'MISS'}    "
            f"{check.recall_at_5:.2f}  {check.reciprocal_rank:.2f}  {check.top_cosine:.3f}"
        )
    total = len(checks)
    known = [check.top_cosine for check in checks if check.difficulty != "unknown"]
    unknown = [check.top_cosine for check in checks if check.difficulty == "unknown"]
    print(
        f"\n{split}: n={total}  Recall@5={mean([c.recall_at_5 for c in checks]):.2f}  "
        f"MRR={mean([c.reciprocal_rank for c in checks]):.2f}  "
        f"origin={sum(c.origin_correct for c in checks)}/{total}  "
        f"baseline category={sum(c.category_correct for c in checks)}/{total}"
    )
    print(
        f"top cosine: known min={min(known, default=0):.3f} mean={mean(known):.3f}; "
        f"unknown max={max(unknown, default=0):.3f} mean={mean(unknown):.3f}"
    )


if __name__ == "__main__":
    main()
