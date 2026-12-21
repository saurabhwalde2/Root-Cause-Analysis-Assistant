-- Reviews and the records of model and tool calls are append-only for the API's role, which
-- never changes them. To undo: GRANT UPDATE on the same three tables to rca_app.
REVOKE UPDATE ON app.human_reviews, app.llm_calls, app.tool_calls FROM rca_app;
