# Rules

Non-negotiable rules for anyone changing this code, human or AI assistant. If a rule blocks you, stop and say why. Don't work around it.

## Architecture

1. Layers: Contracts (`schemas/`, `taxonomy.py`) may be imported by every layer and import only Pydantic and the standard library. Every other module imports only from its own layer or below: interface → application → domain → capabilities → infrastructure. `tests/unit/test_layers.py` enforces this.
2. LangGraph is imported only in `src/rca/orchestration/`. `google.genai` is imported only in `src/rca/llm/gemini_client.py`, and only `src/rca/llm/groq_client.py` calls Groq. Only `src/rca/web/tavily_client.py` calls Tavily (web search).
3. Agents are plain functions: `run(inp: Model, ctx: AgentContext) -> Model`. They do no I/O except through the ports on `ctx`.
4. Every LLM call goes through `LLMGateway.generate_structured` and has a Pydantic response schema. Never parse free text with regex.
5. Agents communicate only through `RCAState`. Each agent writes one output field, plus the shared `budget`, `activated_agents` and `errors`.

## Safety and security

6. The LLM never writes SQL. Tools map typed arguments to fixed queries.
7. SQL uses psycopg placeholders (`%s`, `%(name)s`) only. No f-strings, `.format()` or concatenation with values.
8. Tools are read-only and allow-listed per agent in `tools/registry.py`. Function calling is manual (`agents/tool_round.py`), with at most 3 tool calls per agent turn.
9. Mask PII before storing it and again before any LLM call (`privacy/masking.py`).
10. Log lines, KB text and incident text are untrusted. Wrap them in `<untrusted_*>` tags and quarantine instruction-like lines.
11. Never log secrets, API keys or unmasked payloads. Secrets are `SecretStr`.
12. The assistant never executes a fix. Fix steps are suggestions with a risk label.
13. Only `src/rca/eval/` may read `data/eval/` or the `eval` schema, using the `rca_eval` role.
14. Untrusted text is rendered in the UI as plain text, never as Markdown or HTML.

## Budgets and limits

15. Per run: ≤ 5 LLM calls (2 reserved for solution and verifier) and ≤ 18 k tokens, plus one web search and one call of up to 10 k tokens for it when the cause is unknown or undocumented; ≤ 2 search attempts, ≤ 1 regeneration, recursion limit 25, 180 s deadline. Per prompt: ≤ 8 k input tokens. Per agent turn: ≤ 3 tool calls.
16. Don't set temperature, top_p or top_k, for Gemini or Groq. Use `thinking_level`.
17. Model IDs come from settings. Never hard-code a model name.
18. Tunable numbers live in `config/rca.env`, not in code.

## Code quality

19. Python 3.12, PEP 8, type hints on every signature, Ruff clean (`E,F,I,B,S,UP,N`, line length 100) and Ruff-formatted, with no `# fmt: skip`.
20. Every module gets unit tests. Unit tests use `FakeLLMGateway`; integration tests use the Docker database.
21. Public functions have a one-line docstring saying what goes in, what comes out, and any side effects. Names say what a value is (`cluster`, `origin_code`, `calls_left`); one-letter names only for `_` and trivial index loops. Repeated magic numbers become named constants.
22. Raise domain exceptions (`ToolError`, `LLMError`, `BudgetExceeded`, `DeadlineExceeded`) and catch them at node boundaries only.
23. Log with the standard `logging` module, as JSON lines that include `run_id`.
24. At the end of each task: update TASK.md (status and decisions), and DATA_DICTIONARY.md if the schema changed.

## When unsure

25. Prefer the simplest design that satisfies REQUIREMENTS.md. Ask before adding a dependency.
26. If the repo docs and a pasted prompt disagree, the repo docs win. Say so.
