"""Builds the runtime dependencies (database pools, embedder, tools, gateway) from settings.

    with build_deps(settings) as deps:
        ...

Two connection pools: `rca_app` (autocommit, for run records and the response cache) and
`rca_agent_ro` (read-only, for agent tools only). Closing `Deps` closes both.
"""

import time
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass

import psycopg
from psycopg_pool import ConnectionPool

from rca.agents.context import AgentContext
from rca.config import Settings
from rca.db.catalog import check_catalog
from rca.db.migrate import check_schema
from rca.db.pool import make_pool
from rca.db.repositories import Repository
from rca.llm.gateway import GeminiGateway, LLMGateway
from rca.llm.gemini_client import GeminiClient
from rca.llm.groq_client import GroqClient
from rca.rag.embedder import Embedder, make_embedder
from rca.schemas.web import WebSearch
from rca.tools.registry import ToolRunner
from rca.web.tavily_client import TavilyClient


@dataclass
class Deps:
    """What a process needs, built once: settings, repository, pools, embedder, gateway."""

    settings: Settings
    repo: Repository
    embedder: Embedder
    gateway: LLMGateway | None
    app_pool: ConnectionPool
    agent_pool: ConnectionPool
    web: WebSearch | None = None  # None = no web search

    @contextmanager
    def agent_ro(self) -> Iterator[psycopg.Connection]:
        """A read-only connection for one tool call."""
        with self.agent_pool.connection() as conn:
            yield conn

    def context(
        self,
        run_id: str | None,
        step_id: int | None,
        allowance: int,
        deadline: float | None,
        tokens_left: int | None = None,
        paste_ids: Sequence[int] = (),
    ) -> AgentContext:
        """Everything one agent step needs, with its share of the LLM call and token budget."""
        tools = ToolRunner(self.agent_ro, self.embedder, self.settings, self.repo, paste_ids)
        return AgentContext(
            settings=self.settings,
            tools=tools,
            gateway=self.gateway if allowance else None,
            web=self.web,
            run_id=run_id,
            step_id=step_id,
            deadline=deadline,
            llm_allowance=allowance,
            token_allowance=tokens_left,
        )

    def new_deadline(self) -> float:
        """The deadline for a run starting now (epoch seconds)."""
        return time.time() + self.settings.run_deadline_s

    def close(self) -> None:
        """Close both connection pools."""
        self.app_pool.close()
        self.agent_pool.close()

    def __enter__(self) -> "Deps":
        """Use as `with build_deps(settings) as deps:`."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the pools on leaving the block."""
        self.close()


def llm_configured(settings: Settings) -> bool:
    """True if LLM_ENABLED is on and .env holds a real Gemini key (not the placeholder)."""
    if not settings.llm_enabled:
        return False
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
    return bool(key) and key != "replace-me"


def web_search_configured(settings: Settings) -> bool:
    """True if WEB_SEARCH_ENABLED is on and .env holds a real Tavily key (not the placeholder)."""
    key = settings.tavily_api_key.get_secret_value() if settings.tavily_api_key else ""
    return settings.web_search_enabled and bool(key) and key != "replace-me"


def build_deps(settings: Settings, use_llm: bool = True) -> Deps:
    """Wire everything from settings. The gateway is None if the model is off or use_llm=False.

    Raises MigrationError if the database is behind the code, CatalogError if it belongs to
    another service catalog, and ConfigError if a secret is missing. The masking secret is read
    here so that a bad one stops the start, not the first review comment.
    """
    secret = settings.require("pseudonym_secret").encode()
    app_pool = make_pool(settings, "app", max_size=settings.db_pool_size, autocommit=True)
    try:
        with app_pool.connection() as conn:
            check_schema(conn)
            check_catalog(conn)
    except Exception:
        app_pool.close()
        raise
    agent_pool = make_pool(settings, "agent_ro", max_size=settings.db_pool_size)

    def app_connection() -> AbstractContextManager[psycopg.Connection]:
        """A pooled rca_app connection."""
        return app_pool.connection()

    repo = Repository(app_connection)
    gateway = None
    if use_llm and llm_configured(settings):
        client = GeminiClient(settings.require("gemini_api_key"), settings.llm_timeout_s)
        backup = None
        if settings.llm_model_backup:
            backup = GroqClient(settings.require("groq_api_key"), settings.llm_timeout_s)
        gateway = GeminiGateway(client, settings, repo, secret, backup_client=backup)
    web = None
    if gateway is not None and web_search_configured(settings):  # the model writes the suggestion
        web = TavilyClient(settings.require("tavily_api_key"), settings.web_search_timeout_s)
    return Deps(
        settings=settings,
        repo=repo,
        embedder=make_embedder(settings),
        gateway=gateway,
        app_pool=app_pool,
        agent_pool=agent_pool,
        web=web,
    )
