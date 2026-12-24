"""Routing: pure functions of the state, so every branch is unit-testable.

On-demand specialists come from a registry. Each entry has a trigger that returns the reason it
fired (or None) and its LLM cost. The model may *suggest* a specialist through
`log_findings.requested_specialists`; the suggestion is noted in the reason, but only the trigger
decides whether the specialist runs. Adding a specialist = one agent file, one entry here, one
routing test.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from rca.agents.solution import UNCLEAR_PATTERNS
from rca.agents.verifier import apply_verification
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.knowledge import ChangeReport
from rca.schemas.report import RootCauseReport
from rca.schemas.state import RCAState
from rca.taxonomy import (
    SERVICES,
    RootCauseCategory,
    ServiceId,
    Severity,
    blamed_dependency,
    callers_of,
    is_benign,
)

MIN_CASCADE_SERVICES = 3


@dataclass(frozen=True)
class Specialist:
    """A registry entry: when the specialist runs, its LLM cost, the model's hint."""

    trigger: Callable[[RCAState, int], str | None]  # (state, skew tolerance in ms) -> reason
    llm_cost: int
    hint: str  # the value the model can use in requested_specialists


def is_cascade(state: RCAState, skew_ms: int) -> str | None:
    """Fires on a cascading correlation pattern, or when 3+ services fail in dependency order."""
    correlation = state.correlation
    if correlation is None or correlation.origin_service is None:
        return None
    if correlation.pattern == "cascading":
        return "errors spread from the origin through its callers"
    if state.log_findings is None:
        return None
    chain = _longest_failure_chain(_first_errors(state.log_findings), skew_ms)
    if chain >= MIN_CASCADE_SERVICES:
        return f"{chain} services fail one after another along their dependencies"
    return None


def _first_errors(findings: LogFindings) -> dict[ServiceId, datetime]:
    """When each service first logged a non-benign error code."""
    first: dict[ServiceId, datetime] = {}
    for cluster in findings.clusters:
        if cluster.error_code is None or is_benign(cluster.error_code):
            continue
        seen = first.get(cluster.service)
        first[cluster.service] = min(seen, cluster.first_seen) if seen else cluster.first_seen
    return first


def _longest_failure_chain(first_errors: dict[ServiceId, datetime], skew_ms: int) -> int:
    """Length of the longest dependency path whose callers start failing after their dependency.

    "After" allows for clock skew: a caller may appear up to `skew_ms` earlier than its dependency.
    """
    tolerance = timedelta(milliseconds=skew_ms)

    def longest_from(service: ServiceId, below: frozenset[ServiceId]) -> int:
        """The longest ordered chain of callers above `service`, none of them in `below`."""
        chain = below | {service}  # services can call each other in a ring
        callers = [
            caller
            for caller in first_errors
            if caller not in chain
            and service in SERVICES[caller].depends_on
            and first_errors[caller] >= first_errors[service] - tolerance
        ]
        return 1 + max((longest_from(caller, chain) for caller in callers), default=0)

    return max((longest_from(service, frozenset()) for service in first_errors), default=0)


def has_recent_change(state: RCAState, skew_ms: int) -> str | None:
    """Fires when a suspected service changed in the lookback before the first error."""
    correlation = state.correlation
    if correlation and correlation.recent_changes:
        return f"change {correlation.recent_changes[0]} shortly before the first error"
    return None


SPECIALISTS: dict[str, Specialist] = {
    "cascade_analyzer": Specialist(is_cascade, llm_cost=0, hint="cascade"),
    "change_analyzer": Specialist(has_recent_change, llm_cost=0, hint="change"),
}


def specialist_reasons(state: RCAState, skew_ms: int) -> dict[str, str]:
    """The specialists whose trigger fires, with the reason (noting a matching model suggestion)."""
    requested = set(state.log_findings.requested_specialists) if state.log_findings else set()
    reasons: dict[str, str] = {}
    for name, specialist in SPECIALISTS.items():
        reason = specialist.trigger(state, skew_ms)
        if reason is None or state.budget.calls_left < specialist.llm_cost:
            continue
        if specialist.hint in requested:
            reason += "; also suggested by log analysis"
        reasons[name] = reason
    return reasons


def select_specialists(state: RCAState, skew_ms: int) -> list[str]:
    """The next nodes after correlation: specialists, or straight to search."""
    return list(specialist_reasons(state, skew_ms)) or ["knowledge_search"]


def route_after_search(state: RCAState) -> str:
    """Expand once if nothing relevant was found, then solve."""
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
    if state.verification and not state.verification.llm_checked and not report.deterministic:
        reasons.append("fact check did not run")
    if state.used_backup_provider:
        reasons.append("backup AI provider worked on this report")
    reasons += _moved_origin(report, state.correlation)
    if state.incident.severity == Severity.SEV1:
        reasons.append("SEV1 incident")
    if (state.log_findings and state.log_findings.truncated) or (
        state.correlation and state.correlation.truncated
    ):
        reasons.append("busy window: not every log line was read")
    if state.log_findings and state.log_findings.started_earlier:
        reasons.append("errors already present at the start of the logs: it may have begun earlier")
    if state.pasted_without_time:
        reasons.append("pasted lines without a time: which failure came first is uncertain")
    if state.log_findings and state.log_findings.outside_window():
        reasons.append("added lines from outside the analysis window: check they belong here")
    if report.root_cause_category != RootCauseCategory.UNKNOWN:
        reasons += _unclear_origin(state.correlation)
        reasons += competing_evidence(state.log_findings, state.correlation, state.change)
    return reasons


def _moved_origin(report: RootCauseReport, correlation: CorrelationReport | None) -> list[str]:
    """A review reason naming both services when the report moves the origin correlation found."""
    found = correlation.origin_service if correlation else None
    if found is None or report.origin_service == found:
        return []
    named = report.origin_service or "unknown"
    return [f"starting service differs: report says {named}, logs point to {found}"]


def _unclear_origin(correlation: CorrelationReport | None) -> list[str]:
    """A review reason when correlation could not single out one origin.

    The confidence cap for these patterns equals the review threshold, so the cap alone never
    sends such a report to review.
    """
    if correlation is None or correlation.pattern not in UNCLEAR_PATTERNS:
        return []
    return [f"failure pattern is {correlation.pattern.replace('_', ' ')}: no single origin"]


def competing_evidence(
    findings: LogFindings | None, correlation: CorrelationReport | None, change: ChangeReport | None
) -> list[str]:
    """Signs of a second, concurrent cause that a single named category leaves unexplained.

    Either a change shortly before onset on a service other than the origin that itself failed
    (the change analyser marks it low relevance, but a human should confirm it was unrelated),
    or error codes on a service outside the origin's failure chain (the origin and everything
    that depends on it). A change on a service that did not fail (one the model only pointed
    at) doesn't count. Benign codes, lines without a code, and codes that blame a service in the
    chain don't count either.
    """
    reasons = []
    failed = _failed_services(findings, correlation)
    other_changes = [
        candidate
        for candidate in (change.candidates if change else [])
        if candidate.relevance == "low" and candidate.service in failed
    ]
    if other_changes:
        first = other_changes[0]
        reasons.append(
            f"a change shortly before onset on {first.service}, which also failed: "
            f"chg:{first.change_id}"
        )
    origin = correlation.origin_service if correlation else None
    if origin is None or findings is None:
        return reasons
    chain = {origin, *callers_of(origin)}
    for cluster in findings.clusters:
        code = cluster.error_code
        if code is None or is_benign(code) or cluster.service in chain:
            continue
        if blamed_dependency(code) in chain:
            continue
        reasons.append(f"errors outside the failure chain: {code} on {cluster.service}")
        break
    return reasons


def _failed_services(
    findings: LogFindings | None, correlation: CorrelationReport | None
) -> set[ServiceId]:
    """Services with a failure of their own: a timeline entry or a non-benign error code."""
    failed = {entry.service for entry in (correlation.timeline if correlation else [])}
    for cluster in findings.clusters if findings else []:
        if cluster.error_code and not is_benign(cluster.error_code):
            failed.add(cluster.service)
    return failed


def needs_web_search(state: RCAState) -> str | None:
    """Why the web is worth asking: our own documents do not explain this failure. None if they do.

    Each of these also sends the report to a person (an unknown cause, or a capped confidence).
    """
    knowledge = state.knowledge
    if knowledge is not None and not knowledge.relevant:
        return "no known problem matches"
    if knowledge is not None and knowledge.origin_code and not knowledge.origin_code_known:
        return f"no known problem mentions {knowledge.origin_code}"
    report = final_report(state)
    if report is not None and report.root_cause_category == RootCauseCategory.UNKNOWN:
        return "root cause unknown"
    return None


def route_after_verify(state: RCAState, threshold: float = 0.6) -> str:
    """Regenerate once if asked and affordable; else review or finalize."""
    verification, budget = state.verification, state.budget
    wants_revision = verification is not None and verification.verdict == "revise"
    can_regenerate = budget.regenerations < budget.max_regenerations and budget.calls_left >= 1
    if wants_revision and can_regenerate:
        return "regenerate"
    return "review" if review_reasons(state, threshold) else "final"


def route_to_review(state: RCAState, threshold: float, web_on: Callable[[], bool]) -> str:
    """As `route_after_verify`, with the web search on the way to a review that needs it.

    Only for people's own analyses: web results change, so evaluation scores would too.
    """
    route = route_after_verify(state, threshold)
    if route == "review" and state.run_mode == "demo" and web_on() and needs_web_search(state):
        return "web"
    return route
