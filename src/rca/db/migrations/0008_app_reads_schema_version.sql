-- The API compares the applied migrations with its own files when it starts (check_schema).
-- Read only: rca-migrate stays the only writer.
-- Rollback: REVOKE SELECT ON app.schema_version FROM rca_app;
GRANT SELECT ON app.schema_version TO rca_app;
