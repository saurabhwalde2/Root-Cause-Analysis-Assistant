"""The LangGraph workflow (ARCHITECTURE §4). LangGraph is imported only in this package.

intake_guard -> log_analysis -> error_correlation -> [cascade | change]* -> knowledge_search
-> (expand_search -> knowledge_search)? -> solution -> verifier -> (solution again)?
-> human_review? -> finalize
"""

import inspect
from functools import partial

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from rca import taxonomy
from rca.config import Settings
from rca.orchestration.nodes import NODES
from rca.orchestration.routing import route_after_search, route_after_verify, select_specialists
from rca.schemas import evidence, findings, incident, knowledge, report, state
from rca.schemas.state import RCAState
from rca.services.deps import Deps

RECURSION_LIMIT = 25


def _checkpoint_types() -> list[tuple[str, str]]:
    """Every contract type that can appear in a checkpoint, allow-listed for deserialisation."""
    modules = (state, findings, incident, knowledge, report, evidence, taxonomy)
    return [
        (m.__name__, name)
        for m in modules
        for name, obj in inspect.getmembers(m, inspect.isclass)
        if obj.__module__ == m.__name__
    ]


def make_checkpointer(settings: Settings) -> tuple[ConnectionPool, PostgresSaver]:
    """A Postgres checkpointer as rca_app; its tables live in the `orchestration` schema."""
    pool = ConnectionPool(
        settings.dsn("app"),
        min_size=1,
        max_size=4,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
        name="rca-checkpoints",
    )
    pool.open(wait=True, timeout=10)
    saver = PostgresSaver(
        pool, serde=JsonPlusSerializer(allowed_msgpack_modules=_checkpoint_types())
    )
    saver.setup()
    return pool, saver


def build_graph(deps: Deps, checkpointer: PostgresSaver | None) -> CompiledStateGraph:
    g = StateGraph(RCAState)
    for name, fn in NODES.items():
        g.add_node(name, partial(fn, deps=deps))
    g.add_edge(START, "intake_guard")
    g.add_edge("intake_guard", "log_analysis")
    g.add_edge("log_analysis", "error_correlation")
    # fan out to the specialists whose triggers fire (both run in one step), else go straight on
    g.add_conditional_edges(
        "error_correlation",
        select_specialists,
        ["cascade_analyzer", "change_analyzer", "knowledge_search"],
    )
    g.add_edge("cascade_analyzer", "knowledge_search")
    g.add_edge("change_analyzer", "knowledge_search")
    g.add_conditional_edges(
        "knowledge_search", route_after_search, {"expand": "expand_search", "solve": "solution"}
    )
    g.add_edge("expand_search", "knowledge_search")
    g.add_edge("solution", "verifier")
    g.add_conditional_edges(
        "verifier",
        partial(route_after_verify, threshold=deps.settings.review_confidence),
        {"regenerate": "solution", "review": "human_review", "final": "finalize"},
    )
    g.add_edge("human_review", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


def run_config(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}, "recursion_limit": RECURSION_LIMIT}


def resume_with(payload: dict) -> Command:
    """The input that resumes a run paused at human_review."""
    return Command(resume=payload)
