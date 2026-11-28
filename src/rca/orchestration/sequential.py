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
        self.deps = deps
        self.run_id = run_id
        self.deadline = deps.new_deadline()
        self.calls_left = deps.settings.llm_max_calls_per_run if deps.gateway else 0
        self.steps: list[dict[str, Any]] = []

    def step[ResultT: BaseModel](
        self, name: str, allowance: int, agent: Callable[[AgentContext], ResultT]
    ) -> ResultT:
        step_id = self.deps.repo.start_step(self.run_id, name)
        ctx = self.deps.context(self.run_id, step_id, allowance, self.deadline)
        started = time.perf_counter()
        result = agent(ctx)
        duration_ms = int((time.perf_counter() - started) * 1000)
        self.calls_left -= ctx.calls_used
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
    settings = deps.settings
    incident = build_incident(incident_row, settings)
    run_id = deps.repo.start_run(incident.incident_id, run_mode, settings.llm_model_default)
    run = _Run(deps, run_id)
    total_calls = run.calls_left

    log_allowance = max(0, min(LOG_ANALYSIS_MAX_CALLS, run.calls_left - RESERVED_CALLS))
    findings = run.step("log_analysis", log_allowance, lambda ctx: log_analysis.run(incident, ctx))
    correlation_report = run.step(
        "error_correlation", 0, lambda ctx: correlation.run(incident, findings, ctx)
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
