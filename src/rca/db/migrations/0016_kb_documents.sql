-- Drafts that do not come from a fixed incident: a new document, or a new version of one that is
-- in the knowledge base; and the web pages a fix came from. No existing row is changed.
-- Rollback: DELETE FROM app.kb_drafts WHERE incident_id IS NULL; DROP INDEX
-- app.kb_drafts_one_update; ALTER TABLE app.kb_drafts DROP COLUMN replaces_doc_id, DROP COLUMN
-- source_urls, ALTER COLUMN incident_id SET NOT NULL. Documents already published stay, and the
-- versions they replaced stay hidden until their rows in app.kb_withdrawals are deleted.
ALTER TABLE app.kb_drafts ALTER COLUMN incident_id DROP NOT NULL;
ALTER TABLE app.kb_drafts
  ADD COLUMN IF NOT EXISTS replaces_doc_id text,                    -- hidden once this is published
  ADD COLUMN IF NOT EXISTS source_urls text[] NOT NULL DEFAULT '{}';
-- One new version of a document may be waiting or approved at a time.
CREATE UNIQUE INDEX IF NOT EXISTS kb_drafts_one_update ON app.kb_drafts (replaces_doc_id)
  WHERE status IN ('draft', 'approved');
