-- Schemas: app (operational), kb (retrieval corpus), orchestration (LangGraph checkpoints,
-- created at runtime by the checkpointer), eval (ground truth; no grant to app or agent roles).
-- Column meanings: DATA_DICTIONARY.md.

CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS kb;
CREATE SCHEMA IF NOT EXISTS eval;
CREATE SCHEMA IF NOT EXISTS orchestration;

-- ---------------------------------------------------------------- app: observed system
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
  message        text NOT NULL,
  correlation_id text,
  span_id        text,
  http_status    int,
  latency_ms     int,
  attrs          jsonb NOT NULL DEFAULT '{}',
  dataset_tag    text
);
CREATE INDEX log_events_service_ts ON app.log_events (service_id, ts);
CREATE INDEX log_events_ts         ON app.log_events (ts);
CREATE INDEX log_events_corr       ON app.log_events (correlation_id) WHERE correlation_id IS NOT NULL;
CREATE INDEX log_events_code       ON app.log_events (error_code) WHERE error_code IS NOT NULL;

CREATE TABLE app.change_events (
  change_id   text PRIMARY KEY,
  ts          timestamptz NOT NULL,
  service_id  text NOT NULL REFERENCES app.services,
  change_type text NOT NULL
              CHECK (change_type IN ('deploy','config','feature_flag','key_rotation','migration')),
  version     text,
  details     jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX change_events_ts         ON app.change_events (ts);
CREATE INDEX change_events_service_ts ON app.change_events (service_id, ts);

CREATE TABLE app.incidents (
  incident_id       text PRIMARY KEY CHECK (incident_id ~ '^INC-[0-9]{4,6}$'),
  title             text NOT NULL CHECK (length(title) <= 200),
  reported_at       timestamptz NOT NULL,
  severity          text NOT NULL CHECK (severity IN ('SEV1','SEV2','SEV3','SEV4')),
  symptom           text NOT NULL CHECK (length(symptom) <= 2000),
  window_start      timestamptz,
  window_end        timestamptz,
  affected_services text[] NOT NULL DEFAULT '{}'
);

-- ---------------------------------------------------------------- app: assistant runs
CREATE TABLE app.analysis_runs (
  run_id             uuid PRIMARY KEY,
  incident_id        text NOT NULL REFERENCES app.incidents,
  run_mode           text NOT NULL DEFAULT 'demo' CHECK (run_mode IN ('demo','eval','test')),
  status             text NOT NULL
                     CHECK (status IN ('running','awaiting_review','completed','failed')),
  model_name         text,
  started_at         timestamptz NOT NULL DEFAULT now(),
  finished_at        timestamptz,
  llm_calls          int NOT NULL DEFAULT 0,
  tokens_in          int NOT NULL DEFAULT 0,
  tokens_out         int NOT NULL DEFAULT 0,
  tokens_thinking    int NOT NULL DEFAULT 0,
  rate_limit_wait_ms int NOT NULL DEFAULT 0,
  latency_ms         int,
  used_fallback      boolean NOT NULL DEFAULT false,
  deterministic      boolean NOT NULL DEFAULT false,
  error              text
);
CREATE INDEX analysis_runs_incident ON app.analysis_runs (incident_id);
CREATE INDEX analysis_runs_status   ON app.analysis_runs (status);

CREATE TABLE app.agent_steps (
  step_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id      uuid NOT NULL REFERENCES app.analysis_runs ON DELETE CASCADE,
  agent_name  text NOT NULL,
  status      text NOT NULL CHECK (status IN ('ok','fallback','skipped','error')),
  output      jsonb,
  reason      text,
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
CREATE INDEX tool_calls_step ON app.tool_calls (step_id);

-- One row per request sent to Gemini; cache hits are recorded with cached = true.
-- The daily quota is a count over usage_date_pt (the quota day is America/Los_Angeles).
CREATE TABLE app.llm_calls (
  call_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id          uuid REFERENCES app.analysis_runs ON DELETE CASCADE,
  agent_name      text,
  task            text NOT NULL,
  model           text NOT NULL,
  attempt         int NOT NULL DEFAULT 1,
  cached          boolean NOT NULL DEFAULT false,
  valid_first_try boolean,
  repaired        boolean NOT NULL DEFAULT false,
  tokens_in       int NOT NULL DEFAULT 0,
  tokens_out      int NOT NULL DEFAULT 0,
  tokens_thinking int NOT NULL DEFAULT 0,
  latency_ms      int,
  wait_ms         int NOT NULL DEFAULT 0,
  error           text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  usage_date_pt   date NOT NULL DEFAULT (now() AT TIME ZONE 'America/Los_Angeles')::date
);
CREATE INDEX llm_calls_quota ON app.llm_calls (usage_date_pt, model) WHERE NOT cached;
CREATE INDEX llm_calls_run   ON app.llm_calls (run_id);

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
  reviewer           text NOT NULL DEFAULT 'local-user',   -- 'eval-auto' for harness approvals
  reviewed_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX human_reviews_run ON app.human_reviews (run_id);

-- Key: sha256(model, prompt version, system, masked user parts, schema, tools, thinking level).
CREATE TABLE app.llm_cache (
  cache_key  text PRIMARY KEY,
  model      text NOT NULL,
  response   jsonb NOT NULL,
  tokens_in  int,
  tokens_out int,
  created_at timestamptz NOT NULL DEFAULT now(),
  hits       int NOT NULL DEFAULT 0
);

-- ---------------------------------------------------------------- kb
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

-- ---------------------------------------------------------------- eval
CREATE TABLE eval.ground_truth (
  incident_id           text PRIMARY KEY,       -- logical link only: no FK across the trust boundary
  split                 text NOT NULL CHECK (split IN ('dev','test')),
  scenario_type         text NOT NULL,
  difficulty            text NOT NULL
                        CHECK (difficulty IN ('known','noisy','cascading','ambiguous','unknown')),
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
