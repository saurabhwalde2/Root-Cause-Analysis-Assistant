"""Builds the runtime dependencies (DB access, embedder, tools, gateway) from settings."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg

from rca.agents.context import AgentContext
from rca.config import Settings
from rca.db.pool import connect
from rca.db.repositories import Repository
from rca.llm.gateway import GeminiGateway, LLMGateway
from rca.llm.gemini_client import GeminiClient
from rca.rag.embedder import Embedder, make_embedder
from rca.tools.registry import ToolRunner


@dataclass
class Deps:
    settings: Settings
    repo: Repository
    embedder: Embedder
    gateway: LLMGateway | None

    @contextmanager
    def agent_ro(self) -> Iterator[psycopg.Connection]:
        with connect(self.settings, "agent_ro") as conn:
            yield conn

    def context(
        self, run_id: str | None, step_id: int | None, allowance: int, deadline: float | None
    ) -> AgentContext:
        tools = ToolRunner(self.agent_ro, self.embedder, self.settings, self.repo)
        return AgentContext(
            settings=self.settings,
            tools=tools,
            gateway=self.gateway if allowance else None,
            run_id=run_id,
            step_id=step_id,
            deadline=deadline,
            llm_allowance=allowance,
        )

    def new_deadline(self) -> float:
        return time.time() + self.settings.run_deadline_s


def llm_configured(settings: Settings) -> bool:
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
    return bool(key) and key != "replace-me"


def build_deps(settings: Settings, use_llm: bool = True) -> Deps:
    """Wire everything from settings. The gateway is None if no key is set or use_llm=False."""

    @contextmanager
    def app_conn() -> Iterator[psycopg.Connection]:
        with connect(settings, "app", autocommit=True) as conn:
            yield conn

    repo = Repository(app_conn)
    gateway = None
    if use_llm and llm_configured(settings):
        client = GeminiClient(settings.require("gemini_api_key"), settings.llm_timeout_s)
        gateway = GeminiGateway(
            client, settings, repo, settings.require("pseudonym_secret").encode()
        )
    return Deps(settings=settings, repo=repo, embedder=make_embedder(settings), gateway=gateway)
