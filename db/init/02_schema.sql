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

-- One row per file loaded by rca-import (migration 0006).
CREATE TABLE app.imports (
  import_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind         text NOT NULL CHECK (kind IN ('logs', 'changes', 'incidents')),
  source       text NOT NULL,
  file_sha256  text NOT NULL,
  rows_read    int NOT NULL DEFAULT 0,
  rows_loaded  int NOT NULL DEFAULT 0,
  rows_known   int NOT NULL DEFAULT 0,
  rows_refused int NOT NULL DEFAULT 0,
  imported_at  timestamptz NOT NULL DEFAULT now()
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
  dataset_tag    text,
  import_id      bigint REFERENCES app.imports,
  source_key     text,            -- keyed hash that tells a line imported twice
  paste_id       bigint           -- the paste it came from; read only for that incident's runs
);
CREATE UNIQUE INDEX log_events_source_key ON app.log_events (source_key)
  WHERE source_key IS NOT NULL;
CREATE INDEX log_events_service_ts ON app.log_events (service_id, ts);
CREATE INDEX log_events_ts         ON app.log_events (ts);
CREATE INDEX log_events_corr       ON app.log_events (correlation_id) WHERE correlation_id IS NOT NULL;
CREATE INDEX log_events_code       ON app.log_events (error_code) WHERE error_code IS NOT NULL;
CREATE INDEX log_events_import     ON app.log_events (import_id) WHERE import_id IS NOT NULL;
CREATE INDEX log_events_paste      ON app.log_events (paste_id) WHERE paste_id IS NOT NULL;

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

-- ---------------------------------------------------------------- app: accounts (migration 0010)
CREATE TABLE app.users (
  username      text PRIMARY KEY CHECK (username ~ '^[a-z0-9._-]{3,40}$'),
  password_hash text NOT NULL,       -- salted scrypt, never the password
  role          text NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'lead')),
  active        boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE app.sessions (
  token_hash text PRIMARY KEY,       -- SHA-256 of the token in the browser's cookie
  username   text NOT NULL REFERENCES app.users ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
CREATE INDEX sessions_username ON app.sessions (username);
-- No foreign keys in these two (migration 0013): the history must outlive the account, ticket or
-- draft it is about.
CREATE TABLE app.user_changes (
  change_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  username   text NOT NULL,
  old_role   text NOT NULL,
  new_role   text NOT NULL,
  old_active boolean NOT NULL,
  new_active boolean NOT NULL,
  changed_by text NOT NULL,          -- a lead, or 'rca-user' for the command
  changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE app.kb_withdrawals (
  doc_id       text PRIMARY KEY,     -- search leaves this document out; old reports still name it
  withdrawn_by text NOT NULL,
  withdrawn_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.incidents (
  incident_id       text PRIMARY KEY CHECK (incident_id ~ '^INC-[0-9]{4,6}$'),
  title             text NOT NULL CHECK (length(title) <= 200),
  reported_at       timestamptz NOT NULL,
  severity          text NOT NULL CHECK (severity IN ('SEV1','SEV2','SEV3','SEV4')),
  symptom           text NOT NULL CHECK (length(symptom) <= 2000),
  window_start      timestamptz,
  window_end        timestamptz,
  affected_services text[] NOT NULL DEFAULT '{}',
  -- Set by engineers, not by the assistant: has the incident been fixed? (migration 0002)
  status            text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'resolved')),
  status_version    int NOT NULL DEFAULT 0,       -- +1 per change; a stale update is refused
  status_changed_at timestamptz,
  external_ref      text,         -- system and ticket number of an imported incident
  -- Who may see it, besides leads (migration 0010).
  created_by        text REFERENCES app.users,
  assigned_to       text REFERENCES app.users
);
CREATE INDEX incidents_created_by  ON app.incidents (created_by);
CREATE INDEX incidents_assigned_to ON app.incidents (assigned_to);
CREATE UNIQUE INDEX incidents_external_ref ON app.incidents (external_ref);

-- Log text an engineer pasted into an incident (migration 0014); its lines are in log_events.
CREATE TABLE app.pasted_logs (
  paste_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  incident_id  text NOT NULL REFERENCES app.incidents ON DELETE CASCADE,
  text_hash    text NOT NULL,        -- keyed hash that stops the same text being added twice
  lines        int NOT NULL,
  without_time int NOT NULL,         -- of those lines, how many got the incident's report time
  pasted_by    text NOT NULL,
  pasted_at    timestamptz NOT NULL DEFAULT now(),
  removed_by   text,
  removed_at   timestamptz           -- set: later analyses leave its lines out
);
CREATE UNIQUE INDEX pasted_logs_once ON app.pasted_logs (incident_id, text_hash)
  WHERE removed_at IS NULL;
CREATE INDEX pasted_logs_incident ON app.pasted_logs (incident_id);
ALTER TABLE app.log_events
  ADD FOREIGN KEY (paste_id) REFERENCES app.pasted_logs ON DELETE CASCADE;

CREATE TABLE app.incident_status_events (
  event_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  incident_id    text NOT NULL REFERENCES app.incidents ON DELETE CASCADE,
  from_status    text NOT NULL CHECK (from_status IN ('open', 'in_progress', 'resolved')),
  to_status      text NOT NULL CHECK (to_status IN ('open', 'in_progress', 'resolved')),
  comment        text CHECK (length(comment) <= 2000),
  verified_check text CHECK (length(verified_check) <= 500),
  changed_by     text NOT NULL CHECK (length(changed_by) <= 60),
  changed_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX incident_status_events_incident ON app.incident_status_events (incident_id, changed_at);

CREATE TABLE app.incident_assignments (
  assignment_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  incident_id   text NOT NULL REFERENCES app.incidents ON DELETE CASCADE,
  assigned_to   text REFERENCES app.users,          -- null: assigned to nobody
  assigned_by   text NOT NULL REFERENCES app.users,
  assigned_at   timestamptz NOT NULL DEFAULT now(),
  seen_at       timestamptz                         -- when the assignee first opened it
);
CREATE INDEX incident_assignments_incident ON app.incident_assignments (incident_id);
CREATE INDEX incident_assignments_to ON app.incident_assignments (assigned_to);
CREATE INDEX incident_assignments_by ON app.incident_assignments (assigned_by);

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
  error              text,
  started_by         text REFERENCES app.users ON DELETE SET NULL  -- null: evaluation (0013)
);
CREATE INDEX analysis_runs_incident ON app.analysis_runs (incident_id);
CREATE INDEX analysis_runs_status   ON app.analysis_runs (status);
CREATE INDEX analysis_runs_started_by ON app.analysis_runs (started_by, started_at);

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
  reviewer           text NOT NULL DEFAULT 'local-user',   -- 'rca-eval' for harness approvals
  reviewed_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX human_reviews_run ON app.human_reviews (run_id);

-- A reviewer's verdict on each suggested fix step (migration 0003).
CREATE TABLE app.review_step_verdicts (
  review_id  bigint NOT NULL REFERENCES app.human_reviews ON DELETE CASCADE,
  step_order int NOT NULL CHECK (step_order BETWEEN 1 AND 10),
  verdict    text NOT NULL CHECK (verdict IN ('good', 'wrong', 'not_tried')),
  note       text CHECK (length(note) <= 500),
  PRIMARY KEY (review_id, step_order)
);

-- A solution suggested from the web, and whether a person accepted it (migration 0015).
CREATE TABLE app.web_suggestions (
  run_id      uuid PRIMARY KEY REFERENCES app.analysis_runs ON DELETE CASCADE,
  query       text NOT NULL,         -- the words sent to the search service; empty if none were
  outcome     text NOT NULL CHECK (outcome IN ('suggested', 'nothing_useful', 'failed')),
  cause       text NOT NULL,
  steps       jsonb NOT NULL,        -- [{action, risk, how, check, source}]
  sources     jsonb NOT NULL,        -- [{number, title, url}]
  problem     text NOT NULL,         -- why it failed; empty otherwise
  created_at  timestamptz NOT NULL DEFAULT now(),
  decision    text CHECK (decision IN ('accepted', 'rejected')),
  reason      text CHECK (length(reason) <= 500),
  decided_by  text,
  decided_at  timestamptz
);
CREATE INDEX web_suggestions_created ON app.web_suggestions (created_at);

-- Known problems written from fixed incidents. Only rca-kb-learn, as the owner, turns an
-- approved draft into a kb document of type 'learned' (migration 0003). A draft without an
-- incident is a document written on the Knowledge base page (migration 0016).
CREATE TABLE app.kb_drafts (
  draft_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  incident_id      text REFERENCES app.incidents ON DELETE CASCADE,
  title            text NOT NULL CHECK (length(title) <= 200),
  category         text,
  origin_service   text,
  error_codes      text[] NOT NULL DEFAULT '{}',
  symptoms         text NOT NULL CHECK (length(symptoms) <= 1000),
  cause            text NOT NULL CHECK (length(cause) <= 1000),
  fix              text NOT NULL CHECK (length(fix) <= 2000),
  verification     text CHECK (length(verification) <= 500),
  status           text NOT NULL DEFAULT 'draft'
                     CHECK (status IN ('draft', 'approved', 'rejected', 'published', 'withdrawn')),
  created_by       text NOT NULL CHECK (length(created_by) <= 60),
  created_at       timestamptz NOT NULL DEFAULT now(),
  decided_by       text CHECK (length(decided_by) <= 60),
  decided_at       timestamptz,
  published_doc_id text,
  published_at     timestamptz,
  replaces_doc_id  text,                         -- hidden from search once this is published
  source_urls      text[] NOT NULL DEFAULT '{}'  -- the web pages the fix came from
);
CREATE INDEX kb_drafts_status ON app.kb_drafts (status, created_at);
-- One draft per incident may be waiting or approved at a time.
CREATE UNIQUE INDEX kb_drafts_one_open ON app.kb_drafts (incident_id)
  WHERE status IN ('draft', 'approved');
-- And one new version per document.
CREATE UNIQUE INDEX kb_drafts_one_update ON app.kb_drafts (replaces_doc_id)
  WHERE status IN ('draft', 'approved');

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
  doc_type       text NOT NULL
                   CHECK (doc_type IN ('known_issue','postmortem','runbook','other','learned')),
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
CREATE INDEX chunks_doc            ON kb.chunks (doc_id);

-- ---------------------------------------------------------------- eval
CREATE TABLE eval.ground_truth (
  incident_id           text PRIMARY KEY,       -- logical link only: no FK across the trust boundary
  split                 text NOT NULL CHECK (split IN ('dev','test','it')),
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
