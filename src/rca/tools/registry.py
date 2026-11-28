"""Tool registry: what exists, which agent may call what, and the manual function-calling round.

Every call is checked against the calling agent's allow-list, its arguments are validated
against the tool's Pydantic model, and it is recorded in app.tool_calls, refused calls included.
"""

import json
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

import psycopg
from pydantic import BaseModel, TypeAdapter, ValidationError

from rca.config import Settings
from rca.rag.embedder import Embedder
from rca.rag.retriever import RetrievalParams
from rca.schemas import tools as tool_args
from rca.schemas.llm import ToolDecl, ToolPlanLLM
from rca.tools import kb_tools, log_tools


class ToolRecorder(Protocol):
    def record_tool_call(
        self,
        step_id: int | None,
        tool_name: str,
        args: dict,
        rows: int | None,
        allowed: bool,
        duration_ms: int,
        error: str | None,
    ) -> None: ...


@dataclass(frozen=True)
class ToolSpec:
    name: str
    args_model: type[BaseModel]
    fn: Callable[..., Any]
    needs: tuple[str, ...] = ()  # extra dependencies: "embedder", "params", "latency_k"

    @property
    def description(self) -> str:
        return (self.args_model.__doc__ or self.name).strip()


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec("get_error_summary", tool_args.ErrorSummaryArgs, log_tools.get_error_summary),
        ToolSpec("query_logs", tool_args.QueryLogsArgs, log_tools.query_logs),
        ToolSpec("get_trace", tool_args.TraceArgs, log_tools.get_trace),
        ToolSpec(
            "get_failing_spans",
            tool_args.FailingSpansArgs,
            log_tools.get_failing_spans,
            ("latency_k",),
        ),
        ToolSpec("get_service_graph", tool_args.ServiceGraphArgs, log_tools.get_service_graph),
        ToolSpec("get_deploy_events", tool_args.DeployEventsArgs, log_tools.get_deploy_events),
        ToolSpec("search_kb", tool_args.SearchKbArgs, kb_tools.search_kb, ("embedder", "params")),
        ToolSpec("get_kb_doc", tool_args.KbDocArgs, kb_tools.get_kb_doc),
    )
}

TOOLS_BY_AGENT: dict[str, tuple[str, ...]] = {
    "log_analysis": ("get_error_summary", "query_logs"),
    "error_correlation": (
        "get_failing_spans",
        "get_trace",
        "get_service_graph",
        "get_deploy_events",
    ),
    "cascade_analyzer": ("get_failing_spans", "get_service_graph", "get_trace"),
    "change_analyzer": ("get_deploy_events",),
    "knowledge_search": ("search_kb", "get_kb_doc"),
    "solution": (),
    "verifier": (),
    "fallback": ("get_kb_doc",),
}


class ToolNotAllowed(Exception):
    """The agent asked for a tool outside its allow-list."""


@dataclass
class ToolOutcome:
    name: str
    allowed: bool
    ok: bool
    result: Any = None
    error: str | None = None

    def as_prompt_text(self, limit: int = 4000) -> str:
        """Serialise the outcome for a prompt (truncated)."""
        if not self.ok:
            return f"error: {self.error}"
        text = json.dumps(TypeAdapter(Any).dump_python(self.result, mode="json"), default=str)
        return text if len(text) <= limit else text[:limit] + " …(truncated)"


@dataclass
class ToolRunner:
    """Runs tools for agents on a read-only connection and records every call."""

    connect: Callable[[], AbstractContextManager[psycopg.Connection]]
    embedder: Embedder | None
    settings: Settings
    recorder: ToolRecorder
    calls: list[ToolOutcome] = field(default_factory=list)

    def declarations(self, agent: str, only: tuple[str, ...] | None = None) -> list[ToolDecl]:
        names = [name for name in TOOLS_BY_AGENT.get(agent, ()) if only is None or name in only]
        return [
            ToolDecl(
                name=name,
                description=TOOLS[name].description,
                parameters=TOOLS[name].args_model.model_json_schema(),
            )
            for name in names
        ]

    def call(self, agent: str, name: str, args: dict | BaseModel, step_id: int | None) -> Any:
        """Run a tool for `agent`; raises ToolNotAllowed / ValidationError on bad requests."""
        outcome = self.try_call(agent, name, args, step_id)
        if not outcome.allowed:
            raise ToolNotAllowed(outcome.error)
        if not outcome.ok:
            raise RuntimeError(outcome.error)
        return outcome.result

    def try_call(
        self, agent: str, name: str, args: dict | BaseModel, step_id: int | None
    ) -> ToolOutcome:
        """Like call(), but never raises: refusals and errors come back in the outcome."""
        raw = args.model_dump(mode="json") if isinstance(args, BaseModel) else dict(args)
        t0 = time.perf_counter()
        if name not in TOOLS_BY_AGENT.get(agent, ()):
            out = ToolOutcome(name, False, False, error=f"tool {name!r} is not allowed for {agent}")
            return self._done(out, step_id, raw, t0, None)
        spec = TOOLS[name]
        try:
            parsed = spec.args_model.model_validate(raw)
        except ValidationError as exc:
            message = "; ".join(error["msg"] for error in exc.errors())[:300]
            return self._done(ToolOutcome(name, True, False, error=message), step_id, raw, t0, None)
        kwargs: dict[str, Any] = {}
        if "embedder" in spec.needs:
            kwargs["embedder"] = self.embedder
        if "params" in spec.needs:
            kwargs["params"] = retrieval_params(self.settings)
        if "latency_k" in spec.needs:
            kwargs["latency_k"] = self.settings.latency_anomaly_k
        try:
            with self.connect() as conn:
                result = spec.fn(parsed, conn, **kwargs)
        except psycopg.Error as exc:
            out = ToolOutcome(name, True, False, error=f"database error: {type(exc).__name__}")
            return self._done(out, step_id, raw, t0, None)
        rows = len(result) if isinstance(result, list) else None
        return self._done(ToolOutcome(name, True, True, result), step_id, raw, t0, rows)

    def _done(
        self, out: ToolOutcome, step_id: int | None, raw: dict, t0: float, rows: int | None
    ) -> ToolOutcome:
        ms = int((time.perf_counter() - t0) * 1000)
        self.recorder.record_tool_call(step_id, out.name, raw, rows, out.allowed, ms, out.error)
        self.calls.append(out)
        return out


def retrieval_params(s: Settings) -> RetrievalParams:
    return RetrievalParams(
        candidates=s.rag_candidates,
        top_k=s.rag_top_k,
        max_per_doc=s.rag_max_chunks_per_doc,
        rrf_k=s.rrf_k,
        code_boost=s.rrf_code_boost,
        known_issue_bonus=s.rrf_known_issue_bonus,
        ef_search=s.hnsw_ef_search,
    )


class _Gateway(Protocol):
    def generate_structured(self, **kwargs: Any) -> Any: ...


def run_tool_round(
    gateway: _Gateway,
    runner: ToolRunner,
    agent: str,
    *,
    system: str,
    user_parts: list[str],
    step_id: int | None,
    run_id: str | None,
    tools: tuple[str, ...] | None = None,
) -> tuple[list[ToolOutcome], int]:
    """One manual function-calling round: the model may request up to N tool calls.

    Returns the executed outcomes (refusals included) and the LLM calls spent (0 or 1+).
    """
    decls = runner.declarations(agent, tools)
    if not decls:
        return [], 0
    result = gateway.generate_structured(
        task=f"{agent}.tool_round",
        system=system,
        user_parts=user_parts,
        schema=ToolPlanLLM,
        tools=decls,
        thinking="low",
        run_id=run_id,
        agent=agent,
    )
    limit = runner.settings.tool_max_calls_per_turn
    outcomes = [
        runner.try_call(agent, req.name, req.args, step_id) for req in result.tool_requests[:limit]
    ]
    return outcomes, result.calls
