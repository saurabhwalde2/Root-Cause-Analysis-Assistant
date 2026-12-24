"""Plain-Python orchestration of the four core agents, in order.

Used by the retrieval check and `scripts/try_agents.py`, and kept as the documented fallback if
the graph framework ever gets in the way (it calls the same agent functions).
Budget: up to 2 LLM calls for log analysis, the rest for the solution minus one for a verifier.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from rca.agents import correlation, knowledge_search, log_analysis, solution
from rca.agents.context import AgentContext
from rca.agents.intake import build_incident
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import KnowledgeResult
from rca.schemas.report import RootCauseReport
from rca.services.deps import Deps

RESERVED_CALLS = 2  # solution + verifier
LOG_ANALYSIS_MAX_CALLS = 2


@dataclass
class SequentialResult:
    """What each agent produced in a sequential run."""

    run_id: str
    incident: IncidentInput
    findings: LogFindings
    correlation: CorrelationReport
    knowledge: KnowledgeResult
    report: RootCauseReport
    llm_calls: int = 0
    steps: list[dict[str, Any]] = field(default_factory=list)


class _Run:
    """Records each agent step of one sequential run and keeps count of the calls left."""

    def __init__(self, deps: Deps, run_id: str) -> None:
        """Start the clock and the call and token budget for one run."""
        self.deps = deps
        self.run_id = run_id
        self.deadline = deps.new_deadline()
        self.calls_left = deps.settings.llm_max_calls_per_run if deps.gateway else 0
        self.tokens_left = deps.settings.llm_max_tokens_per_run
        self.steps: list[dict[str, Any]] = []

    def step[ResultT: BaseModel](
        self, name: str, allowance: int, agent: Callable[[AgentContext], ResultT]
    ) -> ResultT:
        """Run one agent with `allowance` calls and record it as a step."""
        step_id = self.deps.repo.start_step(self.run_id, name)
        ctx = self.deps.context(self.run_id, step_id, allowance, self.deadline, self.tokens_left)
        started = time.perf_counter()
        try:
            result = agent(ctx)
        except Exception as exc:  # record the failed step; run_sequential fails the run
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            self.deps.repo.finish_step(
                step_id,
                "error",
                None,
                llm_calls=ctx.calls_used,
                tokens_in=ctx.tokens_in,
                tokens_out=ctx.tokens_out,
                duration_ms=elapsed_ms,
                error=f"{type(exc).__name__}: {exc}"[:500],
            )
            raise
        duration_ms = int((time.perf_counter() - started) * 1000)
        self.calls_left -= ctx.calls_used
        self.tokens_left = max(0, self.tokens_left - ctx.tokens_used)
        self.deps.repo.finish_step(
            step_id,
            "fallback" if ctx.notes and allowance else "ok",
            result.model_dump(mode="json"),
            llm_calls=ctx.calls_used,
            tokens_in=ctx.tokens_in,
            tokens_out=ctx.tokens_out,
            duration_ms=duration_ms,
            error="; ".join(ctx.notes) or None,
        )
        self.steps.append(
            {"agent": name, "ms": duration_ms, "llm_calls": ctx.calls_used, "notes": ctx.notes}
        )
        return result


def run_sequential(deps: Deps, incident_row: dict, run_mode: str = "test") -> SequentialResult:
    """Run log analysis, correlation, search and solution in order on one incident.

    The run row is closed like a graph run: `completed` with its totals, or `failed` with the
    reason if an agent raised (the exception is re-raised).
    """
    settings = deps.settings
    incident = build_incident(incident_row, settings)
    run_id = deps.repo.start_run(incident.incident_id, run_mode, settings.llm_model_default)
    try:
        result = _analyse(deps, run_id, incident)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"[:500]
        deps.repo.finish_run(
            run_id, "failed", settings.llm_model_fallback, False, reason, settings.llm_model_backup
        )
        raise
    deps.repo.finish_run(
        run_id,
        "completed",
        settings.llm_model_fallback,
        result.report.deterministic,
        backup_model=settings.llm_model_backup,
    )
    return result


def _analyse(deps: Deps, run_id: str, incident: IncidentInput) -> SequentialResult:
    """The four core agents in order, each recorded as a step of `run_id`."""
    run = _Run(deps, run_id)
    total_calls = run.calls_left

    log_allowance = max(0, min(LOG_ANALYSIS_MAX_CALLS, run.calls_left - RESERVED_CALLS))
    findings = run.step("log_analysis", log_allowance, lambda ctx: log_analysis.run(incident, ctx))
    correlation_report = run.step(
        "error_correlation", 0, lambda ctx: correlation.run(findings, ctx)
    )
    knowledge = run.step(
        "knowledge_search",
        0,
        lambda ctx: knowledge_search.run(incident, findings, correlation_report, ctx),
    )
    solution_allowance = max(0, run.calls_left - 1)  # keep one for a verifier
    report = run.step(
        "solution",
        solution_allowance,
        lambda ctx: solution.run(incident, findings, correlation_report, knowledge, ctx),
    )
    return SequentialResult(
        run_id=run_id,
        incident=incident,
        findings=findings,
        correlation=correlation_report,
        knowledge=knowledge,
        report=report,
        llm_calls=total_calls - run.calls_left,
        steps=run.steps,
    )
