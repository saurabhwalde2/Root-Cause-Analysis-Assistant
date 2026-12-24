-- Who changed whose access, who took a learned fix out of use, and who started each analysis.
-- No existing row is changed: earlier analyses have nobody in started_by.
-- Rollback: DROP TABLE app.user_changes, app.kb_withdrawals; ALTER TABLE app.analysis_runs
-- DROP COLUMN started_by; set status 'withdrawn' in app.kb_drafts back to 'published', then put
-- the old CHECK back. Withdrawn fixes are found again after that.

-- No foreign keys in these two: the history must outlive the account, ticket or draft it is about.
CREATE TABLE IF NOT EXISTS app.user_changes (
  change_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  username   text NOT NULL,
  old_role   text NOT NULL,
  new_role   text NOT NULL,
  old_active boolean NOT NULL,
  new_active boolean NOT NULL,
  changed_by text NOT NULL,          -- a lead, or 'rca-user' for the command
  changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS app.kb_withdrawals (
  doc_id       text PRIMARY KEY,     -- search leaves this document out; old reports still name it
  withdrawn_by text NOT NULL,
  withdrawn_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE app.kb_drafts DROP CONSTRAINT IF EXISTS kb_drafts_status_check;
ALTER TABLE app.kb_drafts ADD CONSTRAINT kb_drafts_status_check
  CHECK (status IN ('draft', 'approved', 'rejected', 'published', 'withdrawn'));

ALTER TABLE app.analysis_runs
  ADD COLUMN IF NOT EXISTS started_by text REFERENCES app.users ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS analysis_runs_started_by ON app.analysis_runs (started_by, started_at);

GRANT SELECT, INSERT ON app.user_changes, app.kb_withdrawals TO rca_app;  -- append-only
GRANT SELECT (doc_id) ON app.kb_withdrawals TO rca_agent_ro;              -- search runs as this role
