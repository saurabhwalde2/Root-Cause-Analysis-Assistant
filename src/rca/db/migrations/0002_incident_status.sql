-- Incident status set by engineers (open, in progress, resolved), separate from the
-- diagnosis, with a history of every change. Mirrors db/init/02_schema.sql and 03_grants.sql,
-- so on a database created after this change it changes nothing.

ALTER TABLE app.incidents
  ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'open'
    CHECK (status IN ('open', 'in_progress', 'resolved')),
  ADD COLUMN IF NOT EXISTS status_version int NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS status_changed_at timestamptz;

CREATE TABLE IF NOT EXISTS app.incident_status_events (
  event_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  incident_id    text NOT NULL REFERENCES app.incidents ON DELETE CASCADE,
  from_status    text NOT NULL CHECK (from_status IN ('open', 'in_progress', 'resolved')),
  to_status      text NOT NULL CHECK (to_status IN ('open', 'in_progress', 'resolved')),
  comment        text CHECK (length(comment) <= 2000),
  verified_check text CHECK (length(verified_check) <= 500),
  changed_by     text NOT NULL CHECK (length(changed_by) <= 60),
  changed_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS incident_status_events_incident
  ON app.incident_status_events (incident_id, changed_at);

GRANT SELECT, INSERT ON app.incident_status_events TO rca_app;
GRANT SELECT ON app.incident_status_events TO rca_eval;
