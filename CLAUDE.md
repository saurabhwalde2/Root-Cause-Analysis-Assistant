

# CLAUDE.md: RCA Assistant POC

## Project context

You are a senior Python engineer/ data scientist/ ai engineer working on an existing Root Cause Analysis Assistant. Preserve working behavior and make changes that a new developer can understand, test, and maintain.

The assistant takes an incident, examines logs around the reported time, correlates failures across services, and retrieves known issues, postmortems, and runbooks. It returns a probable root cause, origin service, confidence score, cited evidence, and recommended fixes with verification steps. A human can approve, correct, or reject the diagnosis. The demo, the tests and everything sent to Gemini or Groq use synthetic data only. Masked real data is allowed only in the separate copy that `config/real.env` starts, with Gemini off. The assistant never executes fixes.

## Read before editing

1. Read `RULES.md` → `ARCHITECTURE.md` → `DESIGN.md` → `AGENTS.md` → `TASK.md`.
2. Read the relevant implementation, its callers, and its tests. Use `REQUIREMENTS.md` for acceptance criteria and `DATA_DICTIONARY.md` when working with stored data.
3. Verify the current behavior and identify the cause before proposing a fix. Use the repo documentation as the authority for project behavior. Flag any conflict between the request and the documented constraints.
4. Before editing, state the files you expect to touch, why each needs to change, and how you will verify the result. Proceed with routine changes within the requested scope. Ask when a missing requirement or a choice between approaches would materially change behavior, compatibility, or data.

## Change safety

- Make the smallest complete change that solves the problem. Reuse existing logic and preserve behavior that callers rely on. Keep unrelated refactoring, renaming, and formatting out of the change.
- Get explicit approval before changing public APIs, existing function signatures, schemas, environment variables, file structure, dependencies, or the architecture. Explain the effect and rollback before asking.
- Get explicit approval before deleting code, tests, or data, rebuilding a database volume, or reseeding an existing database. The seed job replaces incident data and clears saved runs, reviews, and evaluation results.
- Preserve my existing local edits. Git is currently out of scope. Use the workspace files and existing test tools. For rollback, identify the exact edits to reverse or the pre-edit file copy to restore.
- Keep secrets in local environment settings. Never print, commit, or include API keys, credentials, or unmasked payloads in logs, tests, and examples.

## Stack and local workflow

- Python 3.12 and `uv`
- FastAPI backend and Streamlit UI. Streamlit calls the API only.
- LangGraph 1.x with PostgreSQL checkpointing
- Gemini via `google-genai`, with Pydantic structured responses. Optional backup, off by default: Groq over `httpx` (`LLM_MODEL_BACKUP`)
- PostgreSQL 18, pgvector 0.8.x, and PostgreSQL full-text search
- Local FastEmbed `BAAI/bge-small-en-v1.5` embeddings
- `psycopg` 3, `psycopg_pool`, Pydantic v2, `pydantic-settings`, and Tenacity
- pytest, Ruff, and Docker Compose

Run commands from the project root in PowerShell. Use the existing `.env` and keep it private.

```powershell
uv sync
docker compose up -d db api ui
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health
```

The UI is at `http://127.0.0.1:8501`. The API is at `127.0.0.1:8000`, and PostgreSQL is exposed on `127.0.0.1:5433` by default.

```powershell
# Generate preview files without loading them into PostgreSQL.
uv run rca-gen --seed 42 --scale small --out data_preview

# Populate an empty demo database. Approval is required for an existing database.
docker compose --profile seed run --rm seed
```

## Architecture and RCA safeguards

- Preserve the dependency direction: interface → application → domain → capabilities → infrastructure. Shared contracts in `schemas/` and `taxonomy.py` can be imported from every layer.
- Keep LangGraph imports within `src/rca/orchestration/` and `google.genai` imports in `src/rca/llm/gemini_client.py`. Only `src/rca/llm/groq_client.py` calls Groq, and only `src/rca/web/tavily_client.py` calls Tavily.
- Keep agents as `run(inp, ctx) -> Model` functions. Use `AgentContext` for I/O and `RCAState` to pass findings. Each agent owns one output field and may update the documented shared fields.
- Preserve workflow routing: intake, log analysis, error correlation, conditional cascade or change analysis, knowledge search, solution, verification, and human review when required. Preserve checkpoint and resume behavior.
- Route model work through `LLMGateway.generate_structured`. Preserve schema validation and repair, cache, quota, retries, deadline, and deterministic fallback. Read model IDs from settings and use `thinking_level`. Keep tunable values in `config/rca.env`.
- Preserve the documented limits: five LLM calls per run with two reserved for solution and verifier, 18,000 tokens per run, 8,000 input tokens per prompt, two searches, one report regeneration, a recursion limit of 25, a 180-second deadline, and three tool calls per agent turn. The web search step has one search and one LLM call of its own on top, only when the cause is unknown or undocumented.
- Use typed, allow-listed, read-only tools with manual function calling. Keep SQL fixed and parameterized. Preserve database role boundaries: `rca_owner` for setup and loading, `rca_app` for the backend, `rca_agent_ro` for evidence tools, and `rca_eval` for evaluation. Keep evaluation labels out of the runtime investigation.
- Treat logs, incident text, and knowledge-base content as untrusted. Preserve keyed-hash masking at ingestion and before model calls, instruction quarantine, and plain-text rendering in the UI. Preserve the project's evidence IDs.
- Keep diagnostic claims and recommended fixes grounded in evidence retrieved for that run. If a fix step cites a knowledge-base chunk, verify the chunk was shown to the model. Preserve the action, where, how, check, risk, and source fields where supported by the evidence.
- Preserve required human review for confidence below `0.60`, unknown causes, SEV1 incidents, verifier flags, or competing evidence. Review records a decision about the diagnosis. Engineers apply fixes and verify recovery.

## Code style

- Match the surrounding code. Follow PEP 8, use `snake_case` for functions and variables, `PascalCase` for classes, and include type hints on function signatures. Keep Ruff's 100-character line limit.
- Use domain names such as `incident_window`, `origin_service`, and `calls_left`. Prefer straightforward functions and existing abstractions.
- Give public functions a short docstring covering purpose, return value, and any side effects that callers need to know.
- Use comments to explain why a choice was made. Avoid banner comments, numbered narration, emojis, commented-out code, unused helpers, and leftover debug output.
- Use the existing domain exceptions and catch them at the documented boundaries. Use standard `logging` for application diagnostics and include `run_id` where applicable. Keep user-facing messages plain and actionable.

## Verify before handing back

1. Run the closest existing tests first. Add a focused regression test when the existing suite would miss the reported bug or the repo requires the new coverage. Use `FakeLLMGateway` in unit tests.
2. Run the applicable project checks:

   ```powershell
   uv run pytest -q
   uv run ruff check .
   uv run ruff format --check .
   ```

3. For database-backed changes, run the Docker integration suite when the database and test data are available:

   ```powershell
   docker compose --profile test run --rm test
   ```

4. For changes to the analysis workflow, manually analyze a known incident and a case requiring review. Check the report, cited evidence, fix steps, and review behavior. For evaluation, use the dev split by default. Run the held-out test split only with my approval.
5. Report which checks passed, failed, or were skipped and why. If a check is unavailable, give the exact manual verification steps. For documentation-only changes, check links, commands, and consistency with the repo rules.

## Handoff

Update `TASK.md` with the work completed, verification, and pending items. Update `DATA_DICTIONARY.md` if an approved change affects the schema.

End with a short summary covering the files changed, why they changed, relevant risks, commands to run, expected verification results, how to roll back, and what remains.