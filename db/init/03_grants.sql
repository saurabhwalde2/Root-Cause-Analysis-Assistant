-- Least-privilege grants. The matrix is tested in tests/integration/test_db_roles.py.

REVOKE ALL ON SCHEMA app, kb, eval, orchestration FROM PUBLIC;

-- Log columns every non-owner role may read. dataset_tag is deliberately absent: it marks
-- incident windows and would leak which lines belong to an injected fault.
-- (Listed twice below because GRANT has no column-list variable.)

-- ------------------------------------------------------------------ rca_app (API, checkpointer)
GRANT USAGE ON SCHEMA app, kb TO rca_app;
GRANT SELECT ON app.services, app.change_events TO rca_app;
GRANT SELECT (log_id, ts, service_id, host, level, error_code, message, correlation_id,
              span_id, http_status, latency_ms, attrs) ON app.log_events TO rca_app;
-- Pasted logs: the API adds lines but cannot change or delete one.
GRANT INSERT (ts, service_id, level, error_code, message, correlation_id, paste_id)
      ON app.log_events TO rca_app;
GRANT SELECT, INSERT ON app.pasted_logs TO rca_app;
GRANT UPDATE (removed_by, removed_at) ON app.pasted_logs TO rca_app;
GRANT SELECT, INSERT, UPDATE ON app.incidents, app.analysis_runs, app.agent_steps,
      app.rca_reports, app.llm_cache TO rca_app;
-- Reviews and the records of model and tool calls are append-only.
GRANT SELECT, INSERT ON app.human_reviews, app.llm_calls, app.tool_calls TO rca_app;
GRANT SELECT, INSERT ON app.incident_status_events TO rca_app;  -- history is append-only
GRANT SELECT, INSERT ON app.review_step_verdicts TO rca_app;    -- like reviews: append-only
GRANT SELECT, INSERT ON app.web_suggestions TO rca_app;
GRANT UPDATE (decision, reason, decided_by, decided_at) ON app.web_suggestions TO rca_app;
GRANT SELECT, INSERT ON app.kb_drafts TO rca_app;
GRANT UPDATE (status, decided_by, decided_at) ON app.kb_drafts TO rca_app;
GRANT SELECT, INSERT ON app.users TO rca_app;
GRANT UPDATE (role, active, password_hash) ON app.users TO rca_app;
GRANT SELECT, INSERT, DELETE ON app.sessions TO rca_app;
GRANT SELECT, INSERT ON app.incident_assignments TO rca_app;  -- history is append-only
GRANT UPDATE (seen_at) ON app.incident_assignments TO rca_app;
GRANT SELECT, INSERT ON app.user_changes, app.kb_withdrawals TO rca_app;  -- append-only
GRANT SELECT ON ALL TABLES IN SCHEMA kb TO rca_app;
-- The LangGraph checkpointer creates unqualified tables in the first schema on the search
-- path, so orchestration goes first. public stays on the path for the pgvector type/operators.
GRANT USAGE, CREATE ON SCHEMA orchestration TO rca_app;
ALTER ROLE rca_app SET search_path = orchestration, public;
ALTER ROLE rca_app SET statement_timeout = '15s';

-- ------------------------------------------------------------------ rca_agent_ro (agent tools)
GRANT USAGE ON SCHEMA app, kb TO rca_agent_ro;
GRANT SELECT ON app.services, app.change_events TO rca_agent_ro;
GRANT SELECT (log_id, ts, service_id, host, level, error_code, message, correlation_id,
              span_id, http_status, latency_ms, attrs, paste_id) ON app.log_events TO rca_agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA kb TO rca_agent_ro;
GRANT SELECT (doc_id) ON app.kb_withdrawals TO rca_agent_ro;  -- search leaves these out
ALTER ROLE rca_agent_ro SET statement_timeout = '5s';
ALTER ROLE rca_agent_ro SET default_transaction_read_only = on;

-- ------------------------------------------------------------------ rca_eval (evaluation harness)
GRANT USAGE ON SCHEMA app, kb, eval TO rca_eval;
GRANT SELECT ON ALL TABLES IN SCHEMA app, kb TO rca_eval;
REVOKE ALL ON app.users, app.sessions, app.incident_assignments, app.user_changes,
      app.kb_withdrawals, app.pasted_logs, app.web_suggestions FROM rca_eval;  -- people
GRANT SELECT ON eval.ground_truth TO rca_eval;
GRANT SELECT, INSERT ON eval.results TO rca_eval;

-- No grant on schema eval to rca_app or rca_agent_ro.
