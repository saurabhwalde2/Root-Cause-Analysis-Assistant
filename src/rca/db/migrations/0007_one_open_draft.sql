-- One known-problem draft per incident may be waiting or approved at a time. The service checks
-- first, but two requests at once could both pass that check. If this fails on duplicates, reject
-- the waiting ones on the Learned fixes page, or publish the approved ones with rca-kb-learn, and
-- run rca-migrate again.
-- Rollback: DROP INDEX app.kb_drafts_one_open;
CREATE UNIQUE INDEX IF NOT EXISTS kb_drafts_one_open ON app.kb_drafts (incident_id)
  WHERE status IN ('draft', 'approved');
