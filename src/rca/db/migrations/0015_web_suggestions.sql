-- A solution suggested from the web for a run whose cause nobody here has documented, and whether
-- a person accepted it. No existing row is changed.
-- Rollback: DROP TABLE app.web_suggestions;
CREATE TABLE IF NOT EXISTS app.web_suggestions (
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
CREATE INDEX IF NOT EXISTS web_suggestions_created ON app.web_suggestions (created_at);

GRANT SELECT, INSERT ON app.web_suggestions TO rca_app;
GRANT UPDATE (decision, reason, decided_by, decided_at) ON app.web_suggestions TO rca_app;
