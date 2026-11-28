"""Routing: pure functions of the state, so every branch is unit-testable.

On-demand specialists come from a registry. Each entry has a trigger that returns the reason it
fired (or None) and its LLM cost. The model may *suggest* a specialist through
`log_findings.requested_specialists`, but it can only pick from this registry. Adding a
specialist = one agent file, one entry here, one routing test.
"""

from collections.abc import Callable
from dataclasses import dataclass

from rca.agents.verifier import apply_verification
from rca.schemas.state import RCAState
from rca.taxonomy import RootCauseCategory, Severity, dependency_depth


@dataclass(frozen=True)
class Specialist:
    trigger: Callable[[RCAState], str | None]
    llm_cost: int
    hint: str  # the value the model can use in requested_specialists


def is_cascade(state: RCAState) -> str | None:
    c = state.correlation
    if c is None or c.origin_service is None:
        return None
    if c.pattern == "cascading":
        return "errors spread from the origin through its callers"
    failing = {t.service for t in c.timeline}
    if len(failing) >= 3 and dependency_depth(c.origin_service) >= 1:
        return f"{len(failing)} services fail, starting below the edge"
    return None


def has_recent_change(state: RCAState) -> str | None:
    c = state.correlation
    if c and c.recent_changes:
        return f"change {c.recent_changes[0]} shortly before the first error"
    return None


SPECIALISTS: dict[str, Specialist] = {
    "cascade_analyzer": Specialist(is_cascade, llm_cost=0, hint="cascade"),
    "change_analyzer": Specialist(has_recent_change, llm_cost=0, hint="change"),
}


def specialist_reasons(state: RCAState) -> dict[str, str]:
    """The specialists that should run, with the reason each one fires."""
    requested = set(state.log_findings.requested_specialists) if state.log_findings else set()
    out: dict[str, str] = {}
    for name, spec in SPECIALISTS.items():
        reason = spec.trigger(state)
        if reason is None and spec.hint in requested and _trigger_plausible(name, state):
            reason = "suggested by log analysis"
        if reason and state.budget.calls_left >= spec.llm_cost:
            out[name] = reason
    return out


def _trigger_plausible(name: str, state: RCAState) -> bool:
    # A model suggestion alone is not enough: there must be something for the specialist to do.
    c = state.correlation
    if name == "cascade_analyzer":
        return bool(c and len(c.timeline) >= 2)
    if name == "change_analyzer":
        return bool(c and c.first_error_at)
    return False


def select_specialists(state: RCAState) -> list[str]:
    return list(specialist_reasons(state)) or ["knowledge_search"]


def route_after_search(state: RCAState) -> str:
    k = state.knowledge
    b = state.budget
    if k is not None and not k.relevant and b.search_attempts < b.max_search_attempts:
        return "expand"
    return "solve"


def final_report(state: RCAState):
    if state.report is None:
        return None
    if state.verification is None:
        return state.report
    return apply_verification(state.report, state.verification)


def review_reasons(state: RCAState, threshold: float) -> list[str]:
    report = final_report(state)
    reasons = []
    if report is None:
        return ["no report"]
    if report.confidence < threshold:
        reasons.append(f"confidence {report.confidence:.2f} < {threshold}")
    if report.root_cause_category == RootCauseCategory.UNKNOWN:
        reasons.append("root cause unknown")
    if state.verification and state.verification.verdict == "needs_human":
        reasons.append("verifier: needs human")
    if state.incident.severity == Severity.SEV1:
        reasons.append("SEV1 incident")
    return reasons


def route_after_verify(state: RCAState, threshold: float = 0.6) -> str:
    v, b = state.verification, state.budget
    if (
        v is not None
        and v.verdict == "revise"
        and b.regenerations < b.max_regenerations
        and b.calls_left >= 1
    ):
        return "regenerate"
    return "review" if review_reasons(state, threshold) else "final"
