"""Graph nodes: thin adapters that read state, call one agent, and return one state update.

Every node writes an app.agent_steps row (with tool calls and LLM usage attached through the
step ID). A failing critical node fails the run with a readable reason; a failing non-critical
node (specialists, query expansion) records a StepError and the run carries on.
"""

import time
from collections.abc import Callable
from typing import Any

from langgraph.types import interrupt

from rca.agents import cascade, change, correlation, knowledge_search, log_analysis, solution
from rca.agents import verifier as verifier_agent
from rca.agents.context import AgentContext
from rca.orchestration.budget import allowance, spend
from rca.orchestration.routing import final_report, review_reasons, specialist_reasons
from rca.schemas.state import HumanReview, RCAState, StepError
from rca.services.deps import Deps


class NodeFailed(RuntimeError):
    """A critical node failed; the run is marked failed with this message."""


def _step(
    state: RCAState,
    deps: Deps,
    name: str,
    body: Callable[[AgentContext], dict[str, Any]],
    *,
    budget_key: str | None = None,
    critical: bool = True,
    reason: str | None = None,
) -> dict[str, Any]:
    calls = allowance(budget_key or name, state.budget) if deps.gateway else 0
    if time.time() >= state.deadline_at:
        calls = 0  # out of time: deterministic paths only
    step_id = deps.repo.start_step(state.run_id, name, reason)
    ctx = deps.context(state.run_id, step_id, calls, state.deadline_at)
    t0 = time.perf_counter()
    try:
        update = body(ctx)
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        msg = f"{type(exc).__name__}: {exc}"[:500]
        deps.repo.finish_step(
            step_id, "error", None, ctx.calls_used, ctx.tokens_in, ctx.tokens_out, ms, msg
        )
        if critical:
            raise NodeFailed(f"{name} failed: {msg}") from exc
        return {"errors": [StepError(agent=name, error=msg)]}
    ms = int((time.perf_counter() - t0) * 1000)
    output = {k: v.model_dump(mode="json") for k, v in update.items() if hasattr(v, "model_dump")}
    status = "fallback" if ctx.notes else "ok"
    deps.repo.finish_step(
        step_id,
        status,
        output or None,
        ctx.calls_used,
        ctx.tokens_in,
        ctx.tokens_out,
        ms,
        "; ".join(ctx.notes) or None,
    )
    if ctx.calls_used:
        tokens = ctx.tokens_in + ctx.tokens_out + ctx.tokens_thinking
        update["budget"] = spend(update.get("budget", state.budget), ctx.calls_used, tokens)
    update.setdefault("activated_agents", [name if reason is None else f"{name}: {reason}"])
    return update


# ---------------------------------------------------------------------------- nodes
def intake_guard(state: RCAState, deps: Deps) -> dict[str, Any]:
    def body(ctx: AgentContext) -> dict[str, Any]:
        w = state.incident.window
        deps.repo.set_window(state.incident.incident_id, w.start, w.end)
        return {}

    return _step(state, deps, "intake_guard", body)


def log_analysis_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    return _step(
        state,
        deps,
        "log_analysis",
        lambda ctx: {"log_findings": log_analysis.run(state.incident, ctx)},
    )


def error_correlation_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    return _step(
        state,
        deps,
        "error_correlation",
        lambda ctx: {"correlation": correlation.run(state.incident, state.log_findings, ctx)},
    )


def cascade_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    reason = specialist_reasons(state).get("cascade_analyzer")
    return _step(
        state,
        deps,
        "cascade_analyzer",
        lambda ctx: {"cascade": cascade.run(state.correlation, ctx)},
        critical=False,
        reason=reason,
    )


def change_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    reason = specialist_reasons(state).get("change_analyzer")
    return _step(
        state,
        deps,
        "change_analyzer",
        lambda ctx: {"change": change.run(state.log_findings, state.correlation, ctx)},
        critical=False,
        reason=reason,
    )


def knowledge_search_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    def body(ctx: AgentContext) -> dict[str, Any]:
        k = knowledge_search.run(
            state.incident, state.log_findings, state.correlation, ctx, state.change
        )
        b = state.budget.model_copy(update={"search_attempts": state.budget.search_attempts + 1})
        return {"knowledge": k, "budget": b}

    return _step(state, deps, "knowledge_search", body)


def expand_search_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    def body(ctx: AgentContext) -> dict[str, Any]:
        k = knowledge_search.expand(
            state.incident,
            state.log_findings,
            state.correlation,
            state.knowledge,
            ctx,
            state.change,
        )
        b = state.budget.model_copy(update={"search_attempts": state.budget.search_attempts + 1})
        return {"knowledge": k, "budget": b}

    return _step(
        state,
        deps,
        "expand_search",
        body,
        critical=False,
        reason="no relevant knowledge-base match on the first search",
    )


def solution_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    regenerating = state.verification is not None and state.verification.verdict == "revise"
    invalid = state.verification.invalid_refs if regenerating else None
    unsupported = state.verification.unsupported_claims if regenerating else None

    def body(ctx: AgentContext) -> dict[str, Any]:
        rep = solution.run(
            state.incident,
            state.log_findings,
            state.correlation,
            state.knowledge,
            ctx,
            state.change,
            invalid,
            unsupported,
        )
        update: dict[str, Any] = {"report": rep}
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
    left = state.budget.max_regenerations - state.budget.regenerations

    def body(ctx: AgentContext) -> dict[str, Any]:
        v = verifier_agent.run(
            state.report,
            state.log_findings,
            state.correlation,
            state.knowledge,
            ctx,
            state.change,
            left,
            state.verification,
        )
        return {"verification": v}

    return _step(state, deps, "verifier", body)


def human_review_node(state: RCAState, deps: Deps) -> dict[str, Any]:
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
    deps.repo.insert_review(
        state.run_id,
        review.decision,
        review.corrected_category.value if review.corrected_category else None,
        review.corrected_origin.value if review.corrected_origin else None,
        review.comments,
        review.reviewer,
    )
    step_id = deps.repo.start_step(state.run_id, "human_review", "; ".join(reasons))
    deps.repo.finish_step(step_id, "ok", review.model_dump(mode="json"), 0, 0, 0, 0)
    return {"review": review, "activated_agents": [f"human_review: {'; '.join(reasons)}"]}


def finalize_node(state: RCAState, deps: Deps) -> dict[str, Any]:
    report = final_report(state)
    needs_review = bool(review_reasons(state, deps.settings.review_confidence))
    if report is not None:
        deps.repo.save_report(state.run_id, report.model_dump(mode="json"), needs_review)
    deps.repo.finish_run(
        state.run_id,
        "completed",
        deps.settings.llm_model_fallback,
        deterministic=bool(report and report.deterministic),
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
    "human_review": human_review_node,
    "finalize": finalize_node,
}
