-- Deleting an import or a document looks up its rows here; without these it reads the whole table.
-- Creating the first one blocks new log rows while it runs, about a second per million lines.
-- Rollback: DROP INDEX app.log_events_import; DROP INDEX kb.chunks_doc;
CREATE INDEX IF NOT EXISTS log_events_import ON app.log_events (import_id)
  WHERE import_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS chunks_doc ON kb.chunks (doc_id);
