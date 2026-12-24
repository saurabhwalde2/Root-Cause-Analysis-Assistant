"""The LangGraph workflow (ARCHITECTURE §4). LangGraph is imported only in this package.

intake_guard -> log_analysis -> error_correlation -> [cascade | change]* -> knowledge_search
-> expand_search? -> solution -> verifier -> (solution again)?
-> web_search? -> human_review? -> finalize
"""

import inspect
from functools import partial

from langchain_core.runnables import RunnableConfig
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
from rca.orchestration.routing import route_after_search, route_to_review, select_specialists
from rca.schemas import findings, incident, knowledge, report, state, web
from rca.schemas.state import RCAState
from rca.services.deps import Deps

RECURSION_LIMIT = 25


def _checkpoint_types() -> list[tuple[str, str]]:
    """Every contract type that can appear in a checkpoint, allow-listed for deserialisation."""
    modules = (state, findings, incident, knowledge, report, web, taxonomy)
    return [
        (module.__name__, name)
        for module in modules
        for name, cls in inspect.getmembers(module, inspect.isclass)
        if cls.__module__ == module.__name__
    ]


def make_checkpointer(settings: Settings) -> tuple[ConnectionPool, PostgresSaver]:
    """A Postgres checkpointer as rca_app; its tables live in the `orchestration` schema."""
    pool = ConnectionPool(
        settings.dsn("app"),
        min_size=1,
        max_size=settings.checkpoint_pool_size,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        check=ConnectionPool.check_connection,  # drop connections that died with a DB restart
        timeout=settings.db_wait_s,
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
    """The compiled workflow; every node gets `deps` bound, so nodes take only the state."""
    graph = StateGraph(RCAState)
    for name, node in NODES.items():
        graph.add_node(name, partial(node, deps=deps))
    graph.add_edge(START, "intake_guard")
    graph.add_edge("intake_guard", "log_analysis")
    graph.add_edge("log_analysis", "error_correlation")
    # fan out to the specialists whose triggers fire (both run in one step), else go straight on
    graph.add_conditional_edges(
        "error_correlation",
        partial(select_specialists, skew_ms=deps.settings.skew_tolerance_ms),
        ["cascade_analyzer", "change_analyzer", "knowledge_search"],
    )
    graph.add_edge("cascade_analyzer", "knowledge_search")
    graph.add_edge("change_analyzer", "knowledge_search")
    graph.add_conditional_edges(
        "knowledge_search", route_after_search, {"expand": "expand_search", "solve": "solution"}
    )
    # The expanded result goes straight to the solution: sending it back through
    # knowledge_search would re-run the original query and overwrite it.
    graph.add_edge("expand_search", "solution")
    graph.add_edge("solution", "verifier")
    graph.add_conditional_edges(
        "verifier",
        partial(
            route_to_review,
            threshold=deps.settings.review_confidence,
            web_on=lambda: deps.web is not None and deps.gateway is not None,
        ),
        {
            "regenerate": "solution",
            "web": "web_search",
            "review": "human_review",
            "final": "finalize",
        },
    )
    graph.add_edge("web_search", "human_review")
    graph.add_edge("human_review", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


def run_config(run_id: str) -> RunnableConfig:
    """LangGraph config for a run: the run ID is the checkpoint thread."""
    return {"configurable": {"thread_id": run_id}, "recursion_limit": RECURSION_LIMIT}


def resume_with(payload: dict) -> Command:
    """The input that resumes a run paused at human_review."""
    return Command(resume=payload)


def continue_with(update: dict) -> Command:
    """The input that continues a cut-off run after its last saved step, with `update` applied."""
    return Command(update=update)
