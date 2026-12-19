-- Shared tables: documents, NL2SQL knowledge, memory, feedback, logs.
-- IF NOT EXISTS: restarting must not erase memory or learned knowledge.
CREATE SCHEMA IF NOT EXISTS app;
CREATE TABLE IF NOT EXISTS app.documents (
  source_id text PRIMARY KEY, title text NOT NULL, site text, library text, file_type text NOT NULL,
  version text, status text NOT NULL, modified date, language text,
  payloads_removed integer NOT NULL DEFAULT 0);          -- hidden instructions stripped at ingestion
CREATE TABLE IF NOT EXISTS app.chunks (
  chunk_id text PRIMARY KEY, source_id text NOT NULL REFERENCES app.documents ON DELETE CASCADE,
  strategy text NOT NULL, position integer NOT NULL, locator text NOT NULL, content text NOT NULL);
CREATE TABLE IF NOT EXISTS app.chunk_embeddings (
  chunk_id text REFERENCES app.chunks ON DELETE CASCADE, model text, embedding vector NOT NULL,
  PRIMARY KEY (chunk_id, model));
CREATE TABLE IF NOT EXISTS app.kb_items (                -- Datrics knowledge base
  kb_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('table_doc', 'example', 'rule', 'term')),
  name text NOT NULL, content jsonb NOT NULL,
  scope_employee_id integer,                             -- NULL = shared with everyone
  origin text NOT NULL DEFAULT 'seed', created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS app.kb_embeddings (
  kb_id bigint REFERENCES app.kb_items ON DELETE CASCADE, facet text, variant integer, model text,
  embedding vector NOT NULL, PRIMARY KEY (kb_id, facet, variant, model));
CREATE TABLE IF NOT EXISTS app.interactions (            -- short-term memory and monitoring
  message_id uuid PRIMARY KEY, session_id text NOT NULL, employee_id integer NOT NULL, role text NOT NULL,
  question text NOT NULL, rewritten_question text, route text, answer text, refused boolean,
  needs_clarification boolean, sql text, retrieved jsonb, sources jsonb, guardrail jsonb,
  model text, tokens_in integer, tokens_out integer, latency_ms integer,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS interactions_session ON app.interactions (session_id, employee_id, created_at);
CREATE TABLE IF NOT EXISTS app.preferences (             -- long-term memory
  employee_id integer, key text, value text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (employee_id, key));
CREATE TABLE IF NOT EXISTS app.feedback (
  feedback_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  message_id uuid REFERENCES app.interactions, employee_id integer NOT NULL, role text NOT NULL,
  rating integer, correction text, outcome text NOT NULL DEFAULT 'stored',
  created_at timestamptz NOT NULL DEFAULT now());
-- The service role writes here and has no right on HR data.
GRANT USAGE ON SCHEMA app TO chatbot_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO chatbot_app;
GRANT USAGE ON SCHEMA ext TO chatbot_app;
ALTER ROLE chatbot_app SET search_path = app, ext;
