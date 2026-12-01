"""In-memory tool runner for agent unit tests: scripted results, real allow-list checks."""

from typing import Any

from pydantic import SecretStr

from rca.agents.context import AgentContext
from rca.config import Settings
from rca.errors import ToolError
from rca.schemas.llm import ToolDecl
from rca.tools.registry import TOOLS, TOOLS_BY_AGENT, ToolOutcome


def make_settings(**overrides: Any) -> Settings:
    """Settings that ignore .env, with a dummy masking secret and any overrides."""
    values: dict[str, Any] = {"_env_file": None, "pseudonym_secret": SecretStr("s")}
    return Settings(**(values | overrides))


class FakeTools:
    """Answers tool calls from `results` (tool name -> value or callable(args) -> value)."""

    def __init__(self, results: dict[str, Any], settings: Settings | None = None) -> None:
        """Answer tool calls from `results`; record every call in `log`."""
        self.results = results
        self.settings = settings or make_settings()
        self.log: list[tuple[str, str, dict, bool]] = []

    def _resolve(self, name: str, args: dict) -> Any:
        """The scripted result for a tool, called with the args if callable."""
        value = self.results[name]
        return value(args) if callable(value) else value

    def call(self, agent: str, name: str, args: Any, step_id: int | None) -> Any:
        """Check the allow-list and arguments like ToolRunner, then answer."""
        allowed = name in TOOLS_BY_AGENT.get(agent, ())
        raw = args if isinstance(args, dict) else args.model_dump()
        self.log.append((agent, name, raw, allowed))
        if not allowed:
            raise ToolError(f"{name} not allowed for {agent}")
        TOOLS[name].args_model.model_validate(raw)
        return self._resolve(name, raw)

    def try_call(self, agent: str, name: str, args: dict, step_id: int | None) -> ToolOutcome:
        """Like `call`, but refusals and bad arguments come back as outcomes."""
        try:
            return ToolOutcome(name, True, True, self.call(agent, name, args, step_id))
        except ToolError as exc:
            return ToolOutcome(name, False, False, error=str(exc))
        except Exception as exc:  # validation errors become outcomes, as in ToolRunner
            return ToolOutcome(name, True, False, error=str(exc)[:200])

    def declarations(self, agent: str, only: tuple[str, ...] | None = None) -> list[ToolDecl]:
        """Minimal declarations for the tools `agent` may call."""
        names = [n for n in TOOLS_BY_AGENT.get(agent, ()) if only is None or n in only]
        return [ToolDecl(name=n, description="d", parameters={}) for n in names]


def make_ctx(tools: FakeTools, gateway: Any = None, allowance: int = 0) -> AgentContext:
    """An AgentContext over fake tools, with an optional gateway and allowance."""
    return AgentContext(
        settings=tools.settings, tools=tools, gateway=gateway, llm_allowance=allowance
    )
