-- A reviewer's verdict on each suggested fix step, and drafts of known problems written from
-- fixed incidents. A draft reaches the knowledge base only after a person approves it and
-- rca-kb-learn (run as the owner) publishes it as a document of type 'learned', so the API's
-- role never writes to the kb schema. Mirrors db/init/02_schema.sql and 03_grants.sql, so on a
-- database created after this change it changes nothing.

CREATE TABLE IF NOT EXISTS app.review_step_verdicts (
  review_id  bigint NOT NULL REFERENCES app.human_reviews ON DELETE CASCADE,
  step_order int NOT NULL CHECK (step_order BETWEEN 1 AND 10),
  verdict    text NOT NULL CHECK (verdict IN ('good', 'wrong', 'not_tried')),
  note       text CHECK (length(note) <= 500),
  PRIMARY KEY (review_id, step_order)
);

CREATE TABLE IF NOT EXISTS app.kb_drafts (
  draft_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  incident_id      text NOT NULL REFERENCES app.incidents ON DELETE CASCADE,
  title            text NOT NULL CHECK (length(title) <= 200),
  category         text,
  origin_service   text,
  error_codes      text[] NOT NULL DEFAULT '{}',
  symptoms         text NOT NULL CHECK (length(symptoms) <= 1000),
  cause            text NOT NULL CHECK (length(cause) <= 1000),
  fix              text NOT NULL CHECK (length(fix) <= 2000),
  verification     text CHECK (length(verification) <= 500),
  status           text NOT NULL DEFAULT 'draft'
                     CHECK (status IN ('draft', 'approved', 'rejected', 'published')),
  created_by       text NOT NULL CHECK (length(created_by) <= 60),
  created_at       timestamptz NOT NULL DEFAULT now(),
  decided_by       text CHECK (length(decided_by) <= 60),
  decided_at       timestamptz,
  published_doc_id text,
  published_at     timestamptz
);
CREATE INDEX IF NOT EXISTS kb_drafts_status ON app.kb_drafts (status, created_at);

ALTER TABLE kb.documents DROP CONSTRAINT IF EXISTS documents_doc_type_check;
ALTER TABLE kb.documents ADD CONSTRAINT documents_doc_type_check
  CHECK (doc_type IN ('known_issue', 'postmortem', 'runbook', 'other', 'learned'));

GRANT SELECT, INSERT ON app.review_step_verdicts TO rca_app;  -- like reviews: append-only
GRANT SELECT, INSERT ON app.kb_drafts TO rca_app;
GRANT UPDATE (status, decided_by, decided_at) ON app.kb_drafts TO rca_app;
GRANT SELECT ON app.review_step_verdicts, app.kb_drafts TO rca_eval;
