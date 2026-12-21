"""Tool registry: which tools exist, which agent may call which, and how a call is run.

Every call is checked against the calling agent's allow-list, its arguments are validated
against the tool's Pydantic model, and it is recorded in app.tool_calls, refused calls included.
Asking the model which tools to call is agent work and lives in `agents/tool_round.py`.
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
from rca.errors import ToolError
from rca.rag.embedder import Embedder
from rca.rag.retriever import RetrievalParams
from rca.schemas import tools as tool_args
from rca.schemas.llm import ToolDecl
from rca.tools import kb_tools, log_tools


class ToolRecorder(Protocol):
    """Where tool calls are recorded (the Repository, or a test double)."""

    def record_tool_call(
        self,
        step_id: int | None,
        tool_name: str,
        args: dict,
        rows: int | None,
        allowed: bool,
        duration_ms: int,
        error: str | None,
    ) -> None:
        """Record one tool call, refused or not."""


@dataclass(frozen=True)
class ToolSpec:
    """One tool: its argument model, the function that runs it, and what else it needs."""

    name: str
    args_model: type[BaseModel]
    fn: Callable[..., Any]
    needs: tuple[str, ...] = ()  # extra inputs: "embedder", "params", "latency_k", "baseline_min"

    @property
    def description(self) -> str:
        """What the model is told the tool does: the argument model's docstring."""
        return (self.args_model.__doc__ or self.name).strip()


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            "get_error_summary",
            tool_args.ErrorSummaryArgs,
            log_tools.get_error_summary,
            ("baseline_min",),
        ),
        ToolSpec("query_logs", tool_args.QueryLogsArgs, log_tools.query_logs),
        ToolSpec("get_trace", tool_args.TraceArgs, log_tools.get_trace),
        ToolSpec(
            "get_failing_spans",
            tool_args.FailingSpansArgs,
            log_tools.get_failing_spans,
            ("latency_k", "baseline_min"),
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


class ToolNotAllowed(ToolError):
    """The agent asked for a tool outside its allow-list."""


@dataclass
class ToolOutcome:
    """What happened to one tool request: refused, failed, or its result."""

    name: str
    allowed: bool
    ok: bool
    result: Any = None
    error: str | None = None

    def as_prompt_text(self, limit: int = 4000) -> str:
        """The outcome as JSON text for a prompt, cut to `limit` characters."""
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
        """Declarations of the tools `agent` may call (optionally only those in `only`)."""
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
        """Run a tool for `agent` and return its result.

        Raises ToolNotAllowed for a tool outside the allow-list, and ToolError for invalid
        arguments or a database error. Agents that must carry on use `try_call` instead.
        """
        outcome = self.try_call(agent, name, args, step_id)
        if not outcome.allowed:
            raise ToolNotAllowed(outcome.error)
        if not outcome.ok:
            raise ToolError(f"{name}: {outcome.error}")
        return outcome.result

    def try_call(
        self, agent: str, name: str, args: dict | BaseModel, step_id: int | None
    ) -> ToolOutcome:
        """Like `call`, but never raises: refusals and errors come back in the outcome."""
        raw_args = args.model_dump(mode="json") if isinstance(args, BaseModel) else dict(args)
        started = time.perf_counter()
        if name not in TOOLS_BY_AGENT.get(agent, ()):
            refused = ToolOutcome(
                name, False, False, error=f"tool {name!r} is not allowed for {agent}"
            )
            return self._record(refused, step_id, raw_args, started, None)
        spec = TOOLS[name]
        try:
            parsed = spec.args_model.model_validate(raw_args)
        except ValidationError as exc:
            message = "; ".join(error["msg"] for error in exc.errors())[:300]
            invalid = ToolOutcome(name, True, False, error=message)
            return self._record(invalid, step_id, raw_args, started, None)
        try:
            with self.connect() as conn:
                result = spec.fn(parsed, conn, **self._extra_inputs(spec))
        except psycopg.Error as exc:
            failed = ToolOutcome(name, True, False, error=f"database error: {type(exc).__name__}")
            return self._record(failed, step_id, raw_args, started, None)
        rows = len(result) if isinstance(result, list) else None
        return self._record(ToolOutcome(name, True, True, result), step_id, raw_args, started, rows)

    def _extra_inputs(self, spec: ToolSpec) -> dict[str, Any]:
        """The keyword arguments a tool needs besides its validated arguments and connection."""
        available = {
            "embedder": lambda: self.embedder,
            "params": lambda: retrieval_params(self.settings),
            "latency_k": lambda: self.settings.latency_anomaly_k,
            "baseline_min": lambda: self.settings.baseline_lookback_min,
        }
        return {need: available[need]() for need in spec.needs}

    def _record(
        self,
        outcome: ToolOutcome,
        step_id: int | None,
        raw_args: dict,
        started: float,
        rows: int | None,
    ) -> ToolOutcome:
        """Write the call to app.tool_calls, keep it on this runner, and return it."""
        duration_ms = int((time.perf_counter() - started) * 1000)
        self.recorder.record_tool_call(
            step_id, outcome.name, raw_args, rows, outcome.allowed, duration_ms, outcome.error
        )
        self.calls.append(outcome)
        return outcome


def retrieval_params(settings: Settings) -> RetrievalParams:
    """Retrieval settings for `hybrid_search`, taken from config."""
    return RetrievalParams(
        candidates=settings.rag_candidates,
        top_k=settings.rag_top_k,
        max_per_doc=settings.rag_max_chunks_per_doc,
        rrf_k=settings.rrf_k,
        code_boost=settings.rrf_code_boost,
        known_issue_bonus=settings.rrf_known_issue_bonus,
        ef_search=settings.hnsw_ef_search,
        include_learned=settings.rag_include_learned,
    )
