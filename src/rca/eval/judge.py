"""LLM-as-judge on a small sample: one gateway call per incident, clearly labelled as judged.

The judge sees the expected answer (category, origin, key fix actions), the final report and
the evidence the run retrieved, and scores correctness and groundedness from 1 to 5 using the
rubric in llm/prompts/judge.md. Scores are an opinion of a model, not ground truth: the report
says so, and EVALUATION.md records a hand check of five of them.

JudgeLLM is described in a comment: a docstring would go into the schema sent to the model.
"""

import time
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from rca.agents.prompts import load_prompt
from rca.errors import BudgetExceeded, DeadlineExceeded, LLMError, PromptTooLarge
from rca.eval.metrics import mean
from rca.llm.gateway import LLMGateway
from rca.security.guards import untrusted

JUDGE_TIMEOUT_S = 90
MAX_EVIDENCE = 5


# The judge's scores and reasons for one report.
class JudgeLLM(BaseModel):
    correctness: int
    groundedness: int
    justification: str


@dataclass
class JudgeScore:
    """One judged report: scores out of 5 and the judge's reason."""

    incident_id: str
    correctness: int
    groundedness: int
    justification: str


def judge_run(gateway: LLMGateway, run: dict[str, Any], label: dict[str, Any]) -> JudgeScore | None:
    """Score one run; None if the judge call failed (the sample just gets smaller)."""
    prompt = load_prompt("judge")
    report = run.get("report") or {}
    expected = (
        f"<expected>category {label['root_cause_category']}; origin {label['origin_service']}; "
        f"key fix actions: {'; '.join(label['key_fix_actions']) or 'none'}</expected>"
    )
    written = "\n".join(
        [
            f"Category: {report.get('root_cause_category')}",
            f"Origin: {report.get('origin_service')}",
            f"Confidence: {report.get('confidence')}",
            f"Summary: {report.get('summary', '')}",
            "Reasoning:",
            *report.get("reasoning_steps", []),
            "Fix:",
            *[step["action"] for step in report.get("recommended_fix", [])],
        ]
    )
    try:
        result = gateway.generate_structured(
            task="judge.score",
            system=prompt.system,
            user_parts=[
                expected,
                untrusted("report", written),
                *[untrusted("evidence", text) for text in _evidence(run)],
                "Task: score the report.",
            ],
            schema=JudgeLLM,
            thinking="low",
            agent="judge",
            deadline=time.time() + JUDGE_TIMEOUT_S,
            prompt_version=prompt.version,
        )
    except (LLMError, BudgetExceeded, DeadlineExceeded, PromptTooLarge):
        return None
    answer: JudgeLLM = result.data
    return JudgeScore(
        incident_id=label["incident_id"],
        correctness=min(max(answer.correctness, 1), 5),
        groundedness=min(max(answer.groundedness, 1), 5),
        justification=answer.justification.strip()[:400],
    )


def _evidence(run: dict[str, Any]) -> list[str]:
    """The knowledge-base chunks and timeline the run retrieved (latest search wins)."""
    texts: list[str] = []
    for step in reversed(run["steps"]):
        output = step.get("output") or {}
        if "knowledge" in output and not texts:
            knowledge = output["knowledge"]
            hits = knowledge["hits"][:MAX_EVIDENCE]
            if knowledge.get("resolution"):
                hits.append(knowledge["resolution"])
            texts += [f"kb:{hit['chunk_id']} {hit['content']}" for hit in hits]
        if "correlation" in output:
            timeline = output["correlation"]["timeline"]
            texts.append(
                "timeline: "
                + "; ".join(f"{entry['service']} {entry['signal']}" for entry in timeline)
            )
            break
    return texts


def summarise(scores: list[JudgeScore]) -> dict[str, str]:
    """The lines the report prints under "LLM-judged sample"."""
    if not scores:
        return {"result": "no judged cases"}
    summary = {
        "cases judged": str(len(scores)),
        "correctness, mean (1-5)": f"{mean([float(s.correctness) for s in scores]):.2f}",
        "groundedness, mean (1-5)": f"{mean([float(s.groundedness) for s in scores]):.2f}",
        "note": "scores from a model (the default model), not ground truth",
    }
    for score in scores:
        summary[score.incident_id] = (
            f"correctness {score.correctness}, groundedness {score.groundedness}: "
            f"{score.justification}"
        )
    return summary
