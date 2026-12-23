-- Accounts, sign-ins and who may see an incident. An incident is visible to the member who
-- created it, the member it is assigned to, and every lead. No existing row is changed: incidents
-- from before have neither, so only leads see them until they are assigned.
-- Rollback (deletes the accounts): DROP TABLE app.incident_assignments, app.sessions;
-- ALTER TABLE app.incidents DROP COLUMN created_by, DROP COLUMN assigned_to; DROP TABLE app.users;
CREATE TABLE IF NOT EXISTS app.users (
  username      text PRIMARY KEY CHECK (username ~ '^[a-z0-9._-]{3,40}$'),
  password_hash text NOT NULL,       -- salted scrypt, never the password
  role          text NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'lead')),
  active        boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS app.sessions (
  token_hash text PRIMARY KEY,       -- SHA-256 of the token in the browser's cookie
  username   text NOT NULL REFERENCES app.users ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_username ON app.sessions (username);

ALTER TABLE app.incidents ADD COLUMN IF NOT EXISTS created_by  text REFERENCES app.users;
ALTER TABLE app.incidents ADD COLUMN IF NOT EXISTS assigned_to text REFERENCES app.users;
CREATE INDEX IF NOT EXISTS incidents_created_by  ON app.incidents (created_by);
CREATE INDEX IF NOT EXISTS incidents_assigned_to ON app.incidents (assigned_to);

CREATE TABLE IF NOT EXISTS app.incident_assignments (
  assignment_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  incident_id   text NOT NULL REFERENCES app.incidents ON DELETE CASCADE,
  assigned_to   text REFERENCES app.users,          -- null: assigned to nobody
  assigned_by   text NOT NULL REFERENCES app.users,
  assigned_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS incident_assignments_incident ON app.incident_assignments (incident_id);
CREATE INDEX IF NOT EXISTS incident_assignments_to ON app.incident_assignments (assigned_to);
CREATE INDEX IF NOT EXISTS incident_assignments_by ON app.incident_assignments (assigned_by);

-- The API cannot change a stored password: only rca-user can, as rca_owner.
GRANT SELECT, INSERT ON app.users TO rca_app;
GRANT UPDATE (role, active) ON app.users TO rca_app;
GRANT SELECT, INSERT, DELETE ON app.sessions TO rca_app;
GRANT SELECT, INSERT ON app.incident_assignments TO rca_app;  -- history is append-only
