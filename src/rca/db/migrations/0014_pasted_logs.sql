-- Log text an engineer pasted into an incident: who and when, and which log lines came from it.
-- No existing row is changed.
-- Rollback: DELETE FROM app.log_events WHERE paste_id IS NOT NULL (older code would show those
-- lines to every incident); ALTER TABLE app.log_events DROP COLUMN paste_id;
-- DROP TABLE app.pasted_logs; REVOKE INSERT ON app.log_events FROM rca_app.
CREATE TABLE IF NOT EXISTS app.pasted_logs (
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
CREATE UNIQUE INDEX IF NOT EXISTS pasted_logs_once ON app.pasted_logs (incident_id, text_hash)
  WHERE removed_at IS NULL;
CREATE INDEX IF NOT EXISTS pasted_logs_incident ON app.pasted_logs (incident_id);
ALTER TABLE app.log_events
  ADD COLUMN IF NOT EXISTS paste_id bigint REFERENCES app.pasted_logs ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS log_events_paste ON app.log_events (paste_id)
  WHERE paste_id IS NOT NULL;

GRANT SELECT, INSERT ON app.pasted_logs TO rca_app;
GRANT UPDATE (removed_by, removed_at) ON app.pasted_logs TO rca_app;
-- Adding only: the API still cannot change or delete a log line.
GRANT INSERT (ts, service_id, level, error_code, message, correlation_id, paste_id)
  ON app.log_events TO rca_app;
GRANT SELECT (paste_id) ON app.log_events TO rca_agent_ro;  -- the tools filter by it
