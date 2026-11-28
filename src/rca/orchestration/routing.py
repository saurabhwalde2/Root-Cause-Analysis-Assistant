"""Routing: pure functions of the state, so every branch is unit-testable.

On-demand specialists come from a registry. Each entry has a trigger that returns the reason it
fired (or None) and its LLM cost. The model may *suggest* a specialist through
`log_findings.requested_specialists`, but it can only pick from this registry. Adding a
specialist = one agent file, one entry here, one routing test.
"""

from collections.abc import Callable
from dataclasses import dataclass

from rca.agents.verifier import apply_verification
from rca.schemas.report import RootCauseReport
from rca.schemas.state import RCAState
from rca.taxonomy import RootCauseCategory, Severity, dependency_depth


@dataclass(frozen=True)
class Specialist:
    trigger: Callable[[RCAState], str | None]
    llm_cost: int
    hint: str  # the value the model can use in requested_specialists


def is_cascade(state: RCAState) -> str | None:
    correlation = state.correlation
    if correlation is None or correlation.origin_service is None:
        return None
    if correlation.pattern == "cascading":
        return "errors spread from the origin through its callers"
    failing = {entry.service for entry in correlation.timeline}
    if len(failing) >= 3 and dependency_depth(correlation.origin_service) >= 1:
        return f"{len(failing)} services fail, starting below the edge"
    return None


def has_recent_change(state: RCAState) -> str | None:
    correlation = state.correlation
    if correlation and correlation.recent_changes:
        return f"change {correlation.recent_changes[0]} shortly before the first error"
    return None


SPECIALISTS: dict[str, Specialist] = {
    "cascade_analyzer": Specialist(is_cascade, llm_cost=0, hint="cascade"),
    "change_analyzer": Specialist(has_recent_change, llm_cost=0, hint="change"),
}


def specialist_reasons(state: RCAState) -> dict[str, str]:
    """The specialists that should run, with the reason each one fires."""
    requested = set(state.log_findings.requested_specialists) if state.log_findings else set()
    reasons: dict[str, str] = {}
    for name, specialist in SPECIALISTS.items():
        reason = specialist.trigger(state)
        if reason is None and specialist.hint in requested and _has_work(name, state):
            reason = "suggested by log analysis"
        if reason and state.budget.calls_left >= specialist.llm_cost:
            reasons[name] = reason
    return reasons


def _has_work(name: str, state: RCAState) -> bool:
    """A model suggestion alone is not enough: there must be something for the specialist to do."""
    correlation = state.correlation
    if name == "cascade_analyzer":
        return bool(correlation and len(correlation.timeline) >= 2)
    if name == "change_analyzer":
        return bool(correlation and correlation.first_error_at)
    return False


def select_specialists(state: RCAState) -> list[str]:
    return list(specialist_reasons(state)) or ["knowledge_search"]


def route_after_search(state: RCAState) -> str:
    knowledge, budget = state.knowledge, state.budget
    can_retry = budget.search_attempts < budget.max_search_attempts
    if knowledge is not None and not knowledge.relevant and can_retry:
        return "expand"
    return "solve"


def final_report(state: RCAState) -> RootCauseReport | None:
    """The report as the engineer sees it, with the verifier's corrections applied."""
    if state.report is None:
        return None
    if state.verification is None:
        return state.report
    return apply_verification(state.report, state.verification)


def review_reasons(state: RCAState, threshold: float) -> list[str]:
    """Why a human must review this run; an empty list means the report can be finalised."""
    report = final_report(state)
    if report is None:
        return ["no report"]
    reasons = []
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
    verification, budget = state.verification, state.budget
    wants_revision = verification is not None and verification.verdict == "revise"
    can_regenerate = budget.regenerations < budget.max_regenerations and budget.calls_left >= 1
    if wants_revision and can_regenerate:
        return "regenerate"
    return "review" if review_reasons(state, threshold) else "final"
