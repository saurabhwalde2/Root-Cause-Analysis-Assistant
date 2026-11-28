"""Plain-Python orchestration of the four core agents, in order.

Used on Day 2 to exercise the agents before the LangGraph graph exists, and kept as the
documented fallback if the graph framework ever gets in the way (same agent functions).
Budget: 5 LLM calls per run, 2 reserved for solution + verifier.
"""

import time
from dataclasses import dataclass, field
from typing import Any

from rca.agents import correlation, knowledge_search, log_analysis, solution
from rca.agents.context import AgentContext
from rca.agents.intake import build_incident
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import KnowledgeResult
from rca.schemas.report import RootCauseReport
from rca.services.deps import Deps

RESERVED = 2  # solution + verifier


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


def run_sequential(deps: Deps, incident_row: dict, run_mode: str = "test") -> SequentialResult:
    s = deps.settings
    inp = build_incident(incident_row, s)
    run_id = deps.repo.start_run(inp.incident_id, run_mode, s.llm_model_default)
    deadline = deps.new_deadline()
    budget = {"left": s.llm_max_calls_per_run if deps.gateway else 0}
    steps: list[dict[str, Any]] = []

    def step(name: str, allowance: int, fn) -> Any:
        step_id = deps.repo.start_step(run_id, name)
        ctx: AgentContext = deps.context(run_id, step_id, allowance, deadline)
        t0 = time.perf_counter()
        out = fn(ctx)
        ms = int((time.perf_counter() - t0) * 1000)
        budget["left"] -= ctx.calls_used
        status = "fallback" if ctx.notes and allowance else "ok"
        deps.repo.finish_step(
            step_id,
            status,
            out.model_dump(mode="json"),
            ctx.calls_used,
            ctx.tokens_in,
            ctx.tokens_out,
            ms,
            "; ".join(ctx.notes) or None,
        )
        steps.append({"agent": name, "ms": ms, "llm_calls": ctx.calls_used, "notes": ctx.notes})
        return out

    la_allow = max(0, min(2, budget["left"] - RESERVED))
    findings = step("log_analysis", la_allow, lambda c: log_analysis.run(inp, c))
    corr = step("error_correlation", 0, lambda c: correlation.run(inp, findings, c))
    know = step("knowledge_search", 0, lambda c: knowledge_search.run(inp, findings, corr, c))
    sol_allow = max(0, budget["left"] - 1)  # keep one for the verifier (Day 3)
    report = step("solution", sol_allow, lambda c: solution.run(inp, findings, corr, know, c))
    return SequentialResult(
        run_id,
        inp,
        findings,
        corr,
        know,
        report,
        s.llm_max_calls_per_run - budget["left"] if deps.gateway else 0,
        steps,
    )
