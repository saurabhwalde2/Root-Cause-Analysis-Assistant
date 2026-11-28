"""One round of manual function calling, charged to the calling agent's LLM allowance.

The model sees declarations for the tools this agent may use and asks for up to
`tool_max_calls_per_turn` calls. Code then checks every request against the allow-list,
validates its arguments and runs it; refusals and errors come back as outcomes rather than
exceptions, so the agent can carry on.
"""

from rca.agents.context import AgentContext
from rca.schemas.llm import ToolPlanLLM
from rca.tools.registry import ToolOutcome


def run_tool_round(
    ctx: AgentContext,
    agent: str,
    *,
    system: str,
    user_parts: list[str],
    prompt_version: str,
    tools: tuple[str, ...] | None = None,
) -> list[ToolOutcome]:
    """Let the model request tool calls once; return what happened to each request."""
    declarations = ctx.tools.declarations(agent, tools)
    if not declarations:
        return []
    result = ctx.llm(
        agent,
        task=f"{agent}.tool_round",
        system=system,
        user_parts=user_parts,
        schema=ToolPlanLLM,
        tools=declarations,
        thinking="low",
        prompt_version=prompt_version,
    )
    allowed_calls = ctx.settings.tool_max_calls_per_turn
    return [
        ctx.tools.try_call(agent, request.name, request.args, ctx.step_id)
        for request in result.tool_requests[:allowed_calls]
    ]
