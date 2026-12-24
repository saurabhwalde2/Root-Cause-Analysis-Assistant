-- When the assignee first opened an incident after it was given to them. Until then the page
-- tells them about it. Assignments made before this count as not opened yet.
-- Rollback: ALTER TABLE app.incident_assignments DROP COLUMN seen_at;
ALTER TABLE app.incident_assignments ADD COLUMN IF NOT EXISTS seen_at timestamptz;
-- The rest of the history stays append-only.
GRANT UPDATE (seen_at) ON app.incident_assignments TO rca_app;
