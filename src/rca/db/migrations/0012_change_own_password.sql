-- People can change their own password in the app. The API checks the current one first.
-- Rollback: REVOKE UPDATE (password_hash) ON app.users FROM rca_app;
GRANT UPDATE (password_hash) ON app.users TO rca_app;
