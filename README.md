# RCA Assistant (POC)

Multi-agent root cause analysis over logs and known issues. Give it an incident and it reads the logs around it, works out which service failed first, finds matching known issues, postmortems and runbooks, and proposes a root cause with evidence, a confidence score and a fix. An engineer approves or corrects every answer.

> **Synthetic data only.** This build uses the free tier of the Gemini API, where Google may use submitted content to improve its products. See [SECURITY.md](SECURITY.md).

Built with Python 3.12, LangGraph, Gemini Flash-Lite, PostgreSQL 18 + pgvector, FastEmbed, FastAPI and Streamlit, all running locally in Docker Compose.

## Status

Day 3 of 4 complete: the LangGraph workflow with on-demand specialists, a verifier and human review; the API and the Streamlit UI; everything running in Docker Compose (476 passing tests, also inside Docker). On 5 dev incidents run live, one per difficulty, all 5 categories were right and the unknown case abstained and went to review. Day 4 is the evaluation. The design is in [ARCHITECTURE.md](ARCHITECTURE.md) and [DESIGN.md](DESIGN.md); progress is tracked in [TASK.md](TASK.md).

## Prerequisites

- Docker Desktop (running), git, [uv](https://docs.astral.sh/uv/)
- A Gemini API key from Google AI Studio, in a project **without billing enabled**

## Quick start

PowerShell:

```powershell
Copy-Item .env.example .env        # then edit .env: GEMINI_API_KEY, passwords, PSEUDONYM_SECRET
docker compose up -d db
docker compose --profile seed run --rm seed
docker compose up -d api ui        # then open http://127.0.0.1:8501
```

On macOS/Linux, use `cp .env.example .env` for the first line.

## Development

```powershell
uv sync
uv run pytest -q
docker compose --profile test run --rm test   # the same suite inside Docker
uv run ruff check .
uv run rca-gen --seed 42 --scale small --out data
```

## Demo

Pick a cascading incident → Analyze → watch the agent trace → read the root cause and its evidence → Approve or Correct. The full script is in `docs/demo_script.md` (Day 4).

## Documentation

| | |
|---|---|
| [REQUIREMENTS.md](REQUIREMENTS.md) | what must be true for the POC to succeed |
| [ARCHITECTURE.md](ARCHITECTURE.md) | containers, layers, agent graph, data, technology choices |
| [DESIGN.md](DESIGN.md) | state, routing, budgets, retrieval, prompts, error handling, API |
| [AGENTS.md](AGENTS.md) / [RULES.md](RULES.md) | agent catalogue and the rules every change follows |
| [DATA_DICTIONARY.md](DATA_DICTIONARY.md) | tables, columns, codes, taxonomy |
| [SECURITY.md](SECURITY.md) | threat model, data-use statement, checklist |
| [TEST_PLAN.md](TEST_PLAN.md) / [EVALUATION.md](EVALUATION.md) / [ANALYTICS.md](ANALYTICS.md) | how it's tested, measured and monitored |
| [TASK.md](TASK.md) | task board and decisions log |

## Limitations and next steps

Synthetic data, single user, no authentication, batch log ingestion, a single model provider. The proposed next step is a 4–6 week pilot: one real log source, a paid tier or self-hosted model, authentication, and evaluation on 50–100 real past incidents.
