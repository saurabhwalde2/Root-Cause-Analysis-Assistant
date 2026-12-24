"""Graph nodes: thin adapters that read state, call one agent, and return one state update.

Every node writes an app.agent_steps row (with tool calls and LLM usage attached through the
step ID). A failing critical node fails the run with a readable reason; a failing non-critical
node (specialists, query expansion) records a StepError and the run carries on.
"""

import logging
import time
from collections.abc import Callable
from typing import Any

from langgraph.types import interrupt

from rca.agents import (
    cascade,
    change,
    correlation,
    knowledge_search,
    log_analysis,
    solution,
    web_solution,
)
from rca.agents import verifier as verifier_agent
from rca.agents.context import AgentContext
from rca.errors import RCAError
from rca.orchestration.budget import allowance, spend
from rca.orchestration.routing import (
    final_report,
    needs_web_search,
    review_reasons,
    specialist_reasons,
)
from rca.schemas.state import Budget, HumanReview, RCAState, StepError
from rca.schemas.web import WebSuggestion
from rca.services.deps import Deps

log = logging.getLogger(__name__)
WEB_MIN_SECONDS = 45  # a search (10) and a model call (30) with a little to spare


class NodeFailed(RuntimeError):
    """A critical node failed; the run is marked failed with this message."""


def _failure_message(exc: Exception) -> str:
    """What the step trace and the UI show for a failed step.

    Domain errors carry messages written for people. Anything else is a bug or a driver error
    whose text can hold stored values (psycopg's "Failing row contains ..."), so only its type
    is shown; the traceback goes to the API log.
    """
    if isinstance(exc, RCAError):
        return f"{type(exc).__name__}: {exc}"[:500]
    return f"{type(exc).__name__} (details in the API log)"


def _step(
    state: RCAState,
    deps: Deps,
    name: str,
    body: Callable[[AgentContext], dict[str, Any]],
    *,
    budget_key: str | None = None,
    critical: bool = True,
    reason: str | None = None,
    own_tokens: int | None = None,
) -> dict[str, Any]:
    """Run one agent step: give it its LLM allowance, record the step, return the state update.

    `budget_key` names the allowance rule when it differs from the node name (a regeneration
    runs the solution node). `own_tokens` replaces what is left of the run's tokens.
    Non-critical failures become a StepError instead of failing the run.
    """
    out_of_time = time.time() >= state.deadline_at
    calls = 0 if out_of_time or not deps.gateway else allowance(budget_key or name, state.budget)
    step_id = deps.repo.start_step(state.run_id, name, reason)
    tokens_left = own_tokens or max(0, state.budget.max_tokens - state.budget.tokens_used)
    ctx = deps.context(
        state.run_id, step_id, calls, state.deadline_at, tokens_left, state.paste_ids
    )
    started = time.perf_counter()

    def finish(status: str, output: dict | None, error: str | None) -> None:
        """Write the step's status, output and usage."""
        deps.repo.finish_step(
            step_id,
            status,
            output,
            llm_calls=ctx.calls_used,
            tokens_in=ctx.tokens_in,
            tokens_out=ctx.tokens_out,
            duration_ms=int((time.perf_counter() - started) * 1000),
            error=error,
        )

    try:
        update = body(ctx)
    except Exception as exc:
        message = _failure_message(exc)
        if isinstance(exc, RCAError):
            log.warning("%s failed: %s", name, message, extra={"run_id": state.run_id})
        else:
            log.exception("%s failed", name, extra={"run_id": state.run_id})
        finish("error", _switches(ctx) or None, message)
        if critical:
            raise NodeFailed(f"{name} failed: {message}") from exc
        failed: dict[str, Any] = {"errors": [StepError(agent=name, error=message)]}
        if ctx.calls_used:  # what the failed step spent still counts against the run
            failed["budget"] = spend(state.budget, ctx.calls_used, ctx.tokens_used)
        return failed

    output = {
        key: value.model_dump(mode="json")
        for key, value in update.items()
        if hasattr(value, "model_dump")
    }
    output |= _switches(ctx)
    finish("fallback" if ctx.notes else "ok", output or None, "; ".join(ctx.notes) or None)
    if ctx.calls_used:
        update["budget"] = spend(
            update.get("budget", state.budget), ctx.calls_used, ctx.tokens_used
        )
    if ctx.used_backup_provider:
        update["used_backup_provider"] = True
    update.setdefault("activated_agents", [name if reason is None else f"{name}: {reason}"])
    return update


def _switches(ctx: AgentContext) -> dict[str, Any]:
    """The step's `model_switches` output: which AI models gave no answer, and why."""
    if not ctx.switches:
        return {}
    return {"model_switches": [switch.model_dump() for switch in ctx.switches]}


def _next_search_attempt(state: RCAState) -> Budget:
    """The budget with one more search attempt counted."""
    return state.budget.model_copy(update={"search_attempts": state.budget.search_attempts + 1})


# ---------------------------------------------------------------------------- nodes
def intake_guard(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Record the analysis window on the incident."""

    def body(ctx: AgentContext) -> dict[str, Any]:
        """Store the window; the incident itself is already validated."""
        window = state.incident.window
        deps.repo.set_window(state.incident.incident_id, window.start, window.end)
        return {}

    return _step(state, deps, "intake_guard", body)


def log_analysis_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Run log analysis."""
    return _step(
        state,
        deps,
        "log_analysis",
        lambda ctx: {"log_findings": log_analysis.run(state.incident, ctx)},
    )


def error_correlation_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Run error correlation."""
    return _step(
        state,
        deps,
        "error_correlation",
        lambda ctx: {"correlation": correlation.run(state.log_findings, ctx)},
    )


def cascade_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Run the cascade analyser (non-critical)."""
    reason = specialist_reasons(state, deps.settings.skew_tolerance_ms).get("cascade_analyzer")
    return _step(
        state,
        deps,
        "cascade_analyzer",
        lambda ctx: {"cascade": cascade.run(state.correlation, ctx)},
        critical=False,
        reason=reason,
    )


def change_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Run the change analyser (non-critical)."""
    reason = specialist_reasons(state, deps.settings.skew_tolerance_ms).get("change_analyzer")
    return _step(
        state,
        deps,
        "change_analyzer",
        lambda ctx: {"change": change.run(state.log_findings, state.correlation, ctx)},
        critical=False,
        reason=reason,
    )


def knowledge_search_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Run the first knowledge search."""

    def body(ctx: AgentContext) -> dict[str, Any]:
        """Search and count the attempt."""
        knowledge = knowledge_search.run(
            state.incident, state.log_findings, state.correlation, ctx, state.change
        )
        return {"knowledge": knowledge, "budget": _next_search_attempt(state)}

    return _step(state, deps, "knowledge_search", body)


def expand_search_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Search again with an expanded query (non-critical)."""

    def body(ctx: AgentContext) -> dict[str, Any]:
        """Expand the query, search and count the attempt."""
        knowledge = knowledge_search.expand(
            state.incident,
            state.log_findings,
            state.correlation,
            state.knowledge,
            ctx,
            state.change,
        )
        return {"knowledge": knowledge, "budget": _next_search_attempt(state)}

    return _step(
        state,
        deps,
        "expand_search",
        body,
        critical=False,
        reason="no relevant knowledge-base match on the first search",
    )


def solution_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Write the report, or rewrite it with the verifier's feedback."""
    regenerating = state.verification is not None and state.verification.verdict == "revise"
    invalid = state.verification.invalid_refs if regenerating else None
    unsupported = state.verification.unsupported_claims if regenerating else None

    def body(ctx: AgentContext) -> dict[str, Any]:
        """Run the solution agent; count a regeneration."""
        report = solution.run(
            state.incident,
            state.log_findings,
            state.correlation,
            state.knowledge,
            ctx,
            state.change,
            invalid,
            unsupported,
        )
        update: dict[str, Any] = {"report": report}
        if regenerating:
            update["budget"] = state.budget.model_copy(
                update={"regenerations": state.budget.regenerations + 1}
            )
        return update

    return _step(
        state,
        deps,
        "solution",
        body,
        budget_key="regenerate" if regenerating else "solution",
        reason="regeneration: invalid or unsupported references" if regenerating else None,
    )


def verifier_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Check the report; a revision the run can no longer afford becomes a human review."""
    regenerations_left = state.budget.max_regenerations - state.budget.regenerations

    def body(ctx: AgentContext) -> dict[str, Any]:
        """Run the verifier with the regenerations still allowed."""
        verification = verifier_agent.run(
            state.report,
            state.log_findings,
            state.correlation,
            state.knowledge,
            ctx,
            state.change,
            regenerations_left,
            state.verification,
        )
        calls_after = spend(state.budget, ctx.calls_used, ctx.tokens_used).calls_left
        if verification.verdict == "revise" and calls_after < 1:
            # Routing cannot afford the regeneration, so a "revise" would finalize the report
            # with its unsupported claims uncapped and unreviewed; a human checks them instead.
            verification = verification.model_copy(update={"verdict": "needs_human"})
        return {"verification": verification}

    return _step(state, deps, "verifier", body)


def web_search_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Suggest a solution from the web and store it (non-critical); the report does not change."""
    settings = deps.settings

    def body(ctx: AgentContext) -> dict[str, Any]:
        """Search, unless today's searches are used up or too little time is left."""
        if deps.repo.web_searches_today() >= settings.web_search_per_day:
            found = _not_searched(ctx, "today's web searches are used up")
        elif state.deadline_at - time.time() < WEB_MIN_SECONDS:
            found = _not_searched(ctx, "too little time was left for a web search")
        else:
            found = web_solution.run(
                state.incident, state.log_findings, state.correlation, state.knowledge, ctx
            )
        deps.repo.save_web_suggestion(state.run_id, found.model_dump(mode="json"))
        return {"web_suggestion": found}

    return _step(
        state,
        deps,
        "web_search",
        body,
        critical=False,
        reason=needs_web_search(state),
        own_tokens=settings.llm_max_input_tokens + settings.llm_output_allowance_tokens,
    )


def _not_searched(ctx: AgentContext, problem: str) -> WebSuggestion:
    """The outcome when nothing was sent, with the reason also in the step's notes."""
    ctx.notes.append(problem)
    return WebSuggestion(outcome="failed", problem=problem)


def human_review_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Pause for a human decision, then record it."""
    reasons = review_reasons(state, deps.settings.review_confidence)
    report = final_report(state)
    if report is not None:  # the reviewer needs to read it; the upsert is safe to repeat
        deps.repo.save_report(state.run_id, report.model_dump(mode="json"), True)
    decision = interrupt(
        {
            "run_id": state.run_id,
            "reasons": reasons,
            "report": report.model_dump(mode="json") if report else None,
        }
    )
    review = HumanReview.model_validate(decision)
    # The review and its step commit together. If the process dies after the commit but
    # before LangGraph checkpoints this node, the resume runs the node again; the stored step
    # shows the review is already recorded, so it is not stored twice.
    with deps.repo.transaction():
        if not deps.repo.has_review_step(state.run_id):
            deps.repo.insert_review(
                state.run_id,
                review.decision,
                review.corrected_category.value if review.corrected_category else None,
                review.corrected_origin.value if review.corrected_origin else None,
                review.comments,
                review.reviewer,
                [verdict.model_dump() for verdict in review.step_verdicts],
            )
            step_id = deps.repo.start_step(state.run_id, "human_review", "; ".join(reasons))
            deps.repo.finish_step(
                step_id,
                "ok",
                review.model_dump(mode="json"),
                llm_calls=0,
                tokens_in=0,
                tokens_out=0,
                duration_ms=0,
            )
    return {"review": review, "activated_agents": [f"human_review: {'; '.join(reasons)}"]}


def finalize_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    """Save the final report and close the run."""
    report = final_report(state)
    needs_review = bool(review_reasons(state, deps.settings.review_confidence))
    # One transaction, so a crash cannot leave a saved report on a run that still reads as
    # running or awaiting review.
    with deps.repo.transaction():
        if report is not None:
            deps.repo.save_report(state.run_id, report.model_dump(mode="json"), needs_review)
        deps.repo.finish_run(
            state.run_id,
            "completed",
            deps.settings.llm_model_fallback,
            deterministic=bool(report and report.deterministic),
            backup_model=deps.settings.llm_model_backup,
        )
    return {"status": "completed"}


NODES: dict[str, Callable[[RCAState, Deps], dict[str, Any]]] = {
    "intake_guard": intake_guard,
    "log_analysis": log_analysis_node,
    "error_correlation": error_correlation_node,
    "cascade_analyzer": cascade_node,
    "change_analyzer": change_node,
    "knowledge_search": knowledge_search_node,
    "expand_search": expand_search_node,
    "solution": solution_node,
    "verifier": verifier_node,
    "web_search": web_search_node,
    "human_review": human_review_node,
    "finalize": finalize_node,
}
