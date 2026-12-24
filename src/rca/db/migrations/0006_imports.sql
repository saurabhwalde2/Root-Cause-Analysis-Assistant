-- rca-import (docs/REAL_DATA_DESIGN.md): which file a row came from, and the keys that stop a
-- second import of the same line or ticket. Safe to leave in place: older code ignores it.
CREATE TABLE IF NOT EXISTS app.imports (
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
ALTER TABLE app.log_events ADD COLUMN IF NOT EXISTS import_id bigint REFERENCES app.imports;
ALTER TABLE app.log_events ADD COLUMN IF NOT EXISTS source_key text;
CREATE UNIQUE INDEX IF NOT EXISTS log_events_source_key ON app.log_events (source_key)
  WHERE source_key IS NOT NULL;
ALTER TABLE app.incidents ADD COLUMN IF NOT EXISTS external_ref text;
CREATE UNIQUE INDEX IF NOT EXISTS incidents_external_ref ON app.incidents (external_ref);
GRANT SELECT ON app.imports TO rca_eval;
