# Source doc 12 — §10 Appendix: reference code and configuration

> Received from the user on 2026-11-28. The paste had no section heading; this is the appendix that §3.11 and Day 1 task 1.4 call "appendix §10". Kept verbatim as the reference input. Each block was a separate code listing.

## docker-compose.yml (least-privilege environment per service)

```yaml
name: rca
services:
  db:
    image: pgvector/pgvector:0.8.7-pg18        # verify tag on Docker Hub; fallback: pgvector/pgvector:pg18
    environment:                               # only what Postgres + 00_roles.sh need (no API key here)
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      RCA_APP_PASSWORD: ${RCA_APP_PASSWORD}
      RCA_AGENT_RO_PASSWORD: ${RCA_AGENT_RO_PASSWORD}
      RCA_EVAL_PASSWORD: ${RCA_EVAL_PASSWORD}
    ports: ["127.0.0.1:5432:5432"]
    volumes:
      - pgdata:/var/lib/postgresql             # Postgres 18 images keep data under /var/lib/postgresql/18/...
      - ./db/init:/docker-entrypoint-initdb.d:ro   # runs ONLY on first init (empty volume)
    shm_size: 256mb
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 5s
      timeout: 3s
      retries: 20

  api:
    build: { context: ., dockerfile: docker/app.Dockerfile }
    environment:                               # no owner password in the running app
      GEMINI_API_KEY: ${GEMINI_API_KEY}
      LLM_MODEL_DEFAULT: ${LLM_MODEL_DEFAULT}
      LLM_MODEL_QUALITY: ${LLM_MODEL_QUALITY}
      LLM_MODEL_FALLBACK: ${LLM_MODEL_FALLBACK}
      LLM_RPM: ${LLM_RPM}
      LLM_RPD: ${LLM_RPD}
      POSTGRES_DB: ${POSTGRES_DB}
      RCA_APP_PASSWORD: ${RCA_APP_PASSWORD}
      RCA_AGENT_RO_PASSWORD: ${RCA_AGENT_RO_PASSWORD}
      PSEUDONYM_SECRET: ${PSEUDONYM_SECRET}
      DB_HOST: db
    depends_on: { db: { condition: service_healthy } }
    ports: ["127.0.0.1:8000:8000"]
    volumes: ["models:/models"]
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health').status==200 else 1)"]
      interval: 10s
      timeout: 5s
      retries: 12

  ui:
    build: { context: ., dockerfile: docker/ui.Dockerfile }
    environment: { API_BASE_URL: "http://api:8000" }
    depends_on: { api: { condition: service_healthy } }
    ports: ["127.0.0.1:8501:8501"]

  seed:                                        # docker compose --profile seed run --rm seed
    profiles: ["seed"]
    build: { context: ., dockerfile: docker/app.Dockerfile }
    command: ["rca-seed"]
    environment:
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      PSEUDONYM_SECRET: ${PSEUDONYM_SECRET}
      DB_HOST: db
    depends_on: { db: { condition: service_healthy } }
    volumes:
      - ./data/raw:/data/raw:ro
      - ./data/kb:/data/kb:ro
      - ./data/eval:/data/eval:ro              # seed only; NEVER mounted into api
      - models:/models

volumes:
  pgdata: {}
  models: {}
```

## docker/app.Dockerfile

```dockerfile
# syntax=docker/dockerfile:1
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/      # pin a specific uv tag after Day 1
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" FASTEMBED_CACHE=/models PYTHONUNBUFFERED=1
WORKDIR /app
# 1) dependencies only (cached layer)
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project
# 2) project
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable
# 3) non-root
RUN useradd --create-home --uid 10001 app && mkdir -p /models && chown app /models
USER app
EXPOSE 8000
CMD ["uvicorn", "rca.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

## db/init/00_roles.sh

```bash
#!/bin/bash
# Creates login roles from environment variables so passwords never live in SQL files.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_pw="$RCA_APP_PASSWORD" -v ro_pw="$RCA_AGENT_RO_PASSWORD" -v eval_pw="$RCA_EVAL_PASSWORD" <<'EOSQL'
CREATE ROLE rca_app      LOGIN PASSWORD :'app_pw';
CREATE ROLE rca_agent_ro LOGIN PASSWORD :'ro_pw';
CREATE ROLE rca_eval     LOGIN PASSWORD :'eval_pw';
EOSQL
```

## db/init/01_extensions.sql + 02_schema.sql

```sql
-- 01_extensions.sql
CREATE EXTENSION IF NOT EXISTS vector;

-- 02_schema.sql
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS kb;
CREATE SCHEMA IF NOT EXISTS eval;
CREATE SCHEMA IF NOT EXISTS orchestration;

CREATE TABLE app.services (
  service_id text PRIMARY KEY,
  tier       text NOT NULL CHECK (tier IN ('edge','core','data','external')),
  owner_team text NOT NULL,
  depends_on text[] NOT NULL DEFAULT '{}'
);

CREATE TABLE app.log_events (
  log_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ts             timestamptz NOT NULL,
  service_id     text NOT NULL REFERENCES app.services,
  host           text,
  level          text NOT NULL CHECK (level IN ('DEBUG','INFO','WARN','ERROR','FATAL')),
  error_code     text,
  message        text NOT NULL,                 -- masked at ingestion
  correlation_id text,
  span_id        text,
  http_status    int,
  latency_ms     int,
  attrs          jsonb NOT NULL DEFAULT '{}',   -- masked at ingestion
  dataset_tag    text                           -- opaque window id; hidden from agents
);
CREATE INDEX log_events_service_ts ON app.log_events (service_id, ts);
CREATE INDEX log_events_ts         ON app.log_events (ts);
CREATE INDEX log_events_corr       ON app.log_events (correlation_id);
CREATE INDEX log_events_code       ON app.log_events (error_code) WHERE error_code IS NOT NULL;

CREATE TABLE app.change_events (
  change_id   text PRIMARY KEY,
  ts          timestamptz NOT NULL,
  service_id  text NOT NULL REFERENCES app.services,
  change_type text NOT NULL CHECK (change_type IN ('deploy','config','feature_flag','key_rotation','migration')),
  version     text,
  details     jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX change_events_service_ts ON app.change_events (service_id, ts);

CREATE TABLE app.incidents (
  incident_id       text PRIMARY KEY CHECK (incident_id ~ '^INC-[0-9]{4,6}$'),
  title             text NOT NULL CHECK (length(title) <= 200),
  reported_at       timestamptz NOT NULL,
  severity          text NOT NULL CHECK (severity IN ('SEV1','SEV2','SEV3','SEV4')),
  symptom           text NOT NULL CHECK (length(symptom) <= 2000),   -- masked
  window_start      timestamptz,
  window_end        timestamptz,
  affected_services text[] NOT NULL DEFAULT '{}'
);

CREATE TABLE app.analysis_runs (
  run_id      uuid PRIMARY KEY,
  incident_id text NOT NULL REFERENCES app.incidents,
  status      text NOT NULL CHECK (status IN ('running','awaiting_review','completed','failed')),
  model_name  text,
  started_at  timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  llm_calls   int NOT NULL DEFAULT 0,
  tokens_in   int NOT NULL DEFAULT 0,
  tokens_out  int NOT NULL DEFAULT 0,
  latency_ms  int,
  error       text
);
CREATE INDEX analysis_runs_incident ON app.analysis_runs (incident_id);

CREATE TABLE app.agent_steps (
  step_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id      uuid NOT NULL REFERENCES app.analysis_runs ON DELETE CASCADE,
  agent_name  text NOT NULL,
  status      text NOT NULL CHECK (status IN ('ok','fallback','skipped','error')),
  output      jsonb,
  llm_calls   int NOT NULL DEFAULT 0,
  tokens_in   int NOT NULL DEFAULT 0,
  tokens_out  int NOT NULL DEFAULT 0,
  duration_ms int,
  error       text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX agent_steps_run ON app.agent_steps (run_id);

CREATE TABLE app.tool_calls (
  call_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  step_id       bigint NOT NULL REFERENCES app.agent_steps ON DELETE CASCADE,
  tool_name     text NOT NULL,
  args          jsonb NOT NULL,
  rows_returned int,
  allowed       boolean NOT NULL,
  duration_ms   int,
  error         text
);

CREATE TABLE app.rca_reports (
  run_id              uuid PRIMARY KEY REFERENCES app.analysis_runs ON DELETE CASCADE,
  root_cause_category text NOT NULL,
  origin_service      text,
  summary             text NOT NULL,
  confidence          numeric(3,2) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  evidence            jsonb NOT NULL,
  solution            jsonb NOT NULL,
  needs_review        boolean NOT NULL,
  report              jsonb NOT NULL
);

CREATE TABLE app.human_reviews (
  review_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id             uuid NOT NULL REFERENCES app.analysis_runs ON DELETE CASCADE,
  decision           text NOT NULL CHECK (decision IN ('approved','corrected','rejected')),
  corrected_category text,
  corrected_origin   text,
  comments           text CHECK (length(comments) <= 2000),
  reviewer           text NOT NULL DEFAULT 'local-user',
  reviewed_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.llm_cache (
  cache_key  text PRIMARY KEY,                  -- sha256(model + system + contents + schema)
  model      text NOT NULL,
  response   jsonb NOT NULL,
  tokens_in  int,
  tokens_out int,
  created_at timestamptz NOT NULL DEFAULT now(),
  hits       int NOT NULL DEFAULT 0
);

CREATE TABLE app.llm_usage_daily (              -- RPD guard (quota day = America/Los_Angeles)
  usage_date date NOT NULL,
  model      text NOT NULL,
  requests   int  NOT NULL DEFAULT 0,
  PRIMARY KEY (usage_date, model)
);

CREATE TABLE kb.documents (
  doc_id         text PRIMARY KEY,
  doc_type       text NOT NULL CHECK (doc_type IN ('known_issue','postmortem','runbook','other')),
  title          text NOT NULL,
  service_ids    text[] NOT NULL DEFAULT '{}',
  error_codes    text[] NOT NULL DEFAULT '{}',
  category       text,
  source_path    text NOT NULL,
  content_sha256 text NOT NULL,
  ingested_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX documents_codes_gin ON kb.documents USING gin (error_codes);

CREATE TABLE kb.chunks (
  chunk_id    text PRIMARY KEY,                 -- "{doc_id}#c{n}"
  doc_id      text NOT NULL REFERENCES kb.documents ON DELETE CASCADE,
  chunk_index int  NOT NULL,
  content     text NOT NULL,
  embedding   vector(384) NOT NULL,
  embed_model text NOT NULL,
  tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
);
CREATE INDEX chunks_embedding_hnsw ON kb.chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX chunks_tsv_gin        ON kb.chunks USING gin (tsv);

CREATE TABLE eval.ground_truth (
  incident_id           text PRIMARY KEY,       -- logical link to app.incidents (no FK across trust boundary)
  split                 text NOT NULL CHECK (split IN ('dev','test')),
  scenario_type         text NOT NULL,
  difficulty            text NOT NULL CHECK (difficulty IN ('known','noisy','cascading','ambiguous','unknown')),
  root_cause_category   text NOT NULL,
  acceptable_categories text[] NOT NULL DEFAULT '{}',
  origin_service        text,
  key_fix_actions       text[] NOT NULL DEFAULT '{}',
  relevant_doc_ids      text[] NOT NULL DEFAULT '{}',
  hidden_cause          text
);

CREATE TABLE eval.results (
  eval_run_id         text NOT NULL,
  incident_id         text NOT NULL,
  run_id              uuid,
  top1_correct        boolean,
  top3_correct        boolean,
  origin_correct      boolean,
  abstained           boolean,
  recall_at_5         numeric,
  mrr                 numeric,
  citation_valid_rate numeric,
  fix_coverage        numeric,
  solution_score      numeric,
  latency_ms          int,
  llm_calls           int,
  tokens              int,
  created_at          timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (eval_run_id, incident_id)
);
```

## db/init/03_grants.sql

```sql
REVOKE ALL ON SCHEMA app, kb, eval, orchestration FROM PUBLIC;

-- application role
GRANT USAGE ON SCHEMA app, kb TO rca_app;
GRANT SELECT ON app.services, app.log_events, app.change_events TO rca_app;
GRANT SELECT, INSERT, UPDATE ON app.incidents, app.analysis_runs, app.agent_steps, app.tool_calls,
      app.rca_reports, app.human_reviews, app.llm_cache, app.llm_usage_daily TO rca_app;
GRANT SELECT ON ALL TABLES IN SCHEMA kb TO rca_app;
GRANT USAGE, CREATE ON SCHEMA orchestration TO rca_app;   -- LangGraph checkpointer tables only
ALTER ROLE rca_app SET statement_timeout = '15s';

-- agent tools: read-only, column-restricted, short timeout
GRANT USAGE ON SCHEMA app, kb TO rca_agent_ro;
GRANT SELECT ON app.services, app.change_events TO rca_agent_ro;
GRANT SELECT (log_id, ts, service_id, host, level, error_code, message, correlation_id,
              span_id, http_status, latency_ms, attrs) ON app.log_events TO rca_agent_ro;  -- no dataset_tag
GRANT SELECT ON ALL TABLES IN SCHEMA kb TO rca_agent_ro;
ALTER ROLE rca_agent_ro SET statement_timeout = '5s';
ALTER ROLE rca_agent_ro SET default_transaction_read_only = on;

-- evaluation harness
GRANT USAGE ON SCHEMA app, kb, eval TO rca_eval;
GRANT SELECT ON ALL TABLES IN SCHEMA app, kb TO rca_eval;
GRANT SELECT ON eval.ground_truth TO rca_eval;
GRANT SELECT, INSERT ON eval.results TO rca_eval;
-- NOTE: no grant on schema eval to rca_app or rca_agent_ro (tested in tests/security/test_roles.py
```

## src/rca/llm/gemini_client.py (core call)

```python
from google import genai
from google.genai import types


class GeminiClient:
    """The only module that imports google.genai. Stateless generateContent calls."""

    def __init__(self, api_key: str, timeout_s: int) -> None:
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_s * 1000),  # ms
        )

    def generate(
        self,
        *,
        model: str,
        system: str,
        contents: list,
        schema: type | None,
        thinking: str,
        tools: list | None = None,
    ) -> "RawLLMResponse":
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json" if schema else None,
            response_schema=schema,
            thinking_config=types.ThinkingConfig(thinking_level=thinking),
            tools=tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            # temperature/top_p intentionally left at defaults (Google guidance for Gemini 3.x)
        )
        resp = self._client.models.generate_content(model=model, contents=contents, config=config)
        usage = resp.usage_metadata
        return RawLLMResponse(
            parsed=resp.parsed if schema else None,
            text=resp.text,
            function_calls=list(resp.function_calls or []),
            tokens_in=usage.prompt_token_count or 0,
            tokens_out=usage.candidates_token_count or 0,
            tokens_thinking=getattr(usage, "thoughts_token_count", 0) or 0,
            model=model,
        )


# Verify these attribute names against the installed SDK on Day 1 (smoke test) and adjust if needed.
```

## src/rca/privacy/masking.py (core patterns)

```python
import hashlib, hmac, re

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("TOKEN", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}")),
    ("APIKEY", re.compile(r"\b(AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9]{20,})\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),  # confirmed with Luhn below
    ("PHONE", re.compile(r"(?:\+91[ -]?)?\b[6-9]\d{4}[ -]?\d{5}\b")),
    ("IP", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
]


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def mask_text(text: str) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for label, pat in PATTERNS:

        def repl(m: re.Match[str], label: str = label) -> str:
            if label == "CARD":
                digits = re.sub(r"\D", "", m.group())
                if not (13 <= len(digits) <= 19 and _luhn_ok(digits)):
                    return m.group()
            counts[label] = counts.get(label, 0) + 1
            return f"<{label}_{counts[label]}>"

        text = pat.sub(repl, text)
    return text, counts


def pseudonymize_user(user_id: str, secret: bytes) -> str:
    return "user_" + hmac.new(secret, user_id.encode(), hashlib.sha256).hexdigest()[:8]
```
