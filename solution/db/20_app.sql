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
-- Tables found in the documents (N14): one row per table, one row per table line with its named cells.
CREATE TABLE IF NOT EXISTS app.doc_tables (
  table_id text PRIMARY KEY, source_id text NOT NULL REFERENCES app.documents ON DELETE CASCADE,
  locator text NOT NULL, title text, columns jsonb NOT NULL, n_rows integer NOT NULL);
CREATE TABLE IF NOT EXISTS app.doc_table_rows (
  table_id text REFERENCES app.doc_tables ON DELETE CASCADE, row_index integer, cells jsonb NOT NULL,
  PRIMARY KEY (table_id, row_index));
-- "22 000" -> 22000, "56,80 EUR" -> 56.80, "60 %" -> 60. NULL when the cell does not start with a number ("Sur justificatif").
CREATE OR REPLACE FUNCTION app.amount(t text) RETURNS numeric LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN t ~ '^\s*\d' THEN replace(regexp_replace((regexp_match(t, '^\s*(\d[\d  ]*(?:,\d+)?)'))[1], '[  ]', '', 'g'), ',', '.')::numeric END $$;
-- Typed views over the current documents. A table is recognised by its first column.
CREATE OR REPLACE VIEW app.doc_rows AS
  SELECT t.table_id, t.source_id, t.locator, t.columns->>0 AS first_column, r.row_index, r.cells
  FROM app.doc_tables t JOIN app.doc_table_rows r USING (table_id) JOIN app.documents d USING (source_id) WHERE d.status = 'published';
CREATE OR REPLACE VIEW app.policy_expense_caps AS
  SELECT cells->>'Poste' AS item, p.key AS place, p.value AS rule, app.amount(p.value) AS amount,
         CASE WHEN p.value ~ 'TND' THEN 'TND' WHEN p.value ~ '€' THEN 'EUR' END AS currency, source_id, locator
  FROM app.doc_rows CROSS JOIN LATERAL jsonb_each_text(cells - 'Poste') p WHERE first_column = 'Poste';
CREATE OR REPLACE VIEW app.policy_family_leave AS
  SELECT cells->>'Événement' AS event, app.amount(cells->>'Durée (jours ouvrés)') AS working_days, cells->>'Durée (jours ouvrés)' AS rule,
         cells->>'Justificatif' AS proof, source_id, locator FROM app.doc_rows WHERE first_column = 'Événement';
CREATE OR REPLACE VIEW app.policy_seniority_days AS
  SELECT cells->>'Ancienneté' AS seniority, app.amount(cells->>'Jours supplémentaires / an') AS extra_days_per_year, source_id, locator
  FROM app.doc_rows WHERE first_column = 'Ancienneté';
CREATE OR REPLACE VIEW app.policy_remote_days AS
  SELECT cells->>'Famille de métiers' AS job_family, app.amount(cells->>'Jours max / semaine') AS max_days_per_week, cells->>'Remarque' AS note,
         source_id, locator FROM app.doc_rows WHERE first_column = 'Famille de métiers';
CREATE OR REPLACE VIEW app.policy_probation AS
  SELECT cells->>'Catégorie' AS category, cells->>'Durée initiale' AS initial_period, cells->>'Renouvellement' AS renewal, source_id, locator
  FROM app.doc_rows WHERE first_column = 'Catégorie' AND cells ? 'Durée initiale';
CREATE OR REPLACE VIEW app.benefit_health_contributions AS
  SELECT cells->>'Formule' AS formula, app.amount(cells->>'Cotisation totale par mois') AS total_eur_per_month,
         app.amount(cells->>'Part employeur') AS employer_pct, app.amount(cells->>'Part salarié par mois') AS employee_eur_per_month, source_id, locator
  FROM app.doc_rows WHERE first_column = 'Formule';
CREATE OR REPLACE VIEW app.policy_salary_grid AS
  SELECT cells->>'Grade' AS grade, cells->>'Statut' AS status, app.amount(cells->>'Minimum annuel brut (€)') AS min_salary,
         app.amount(cells->>'Maximum annuel brut (€)') AS max_salary, app.amount(cells->>'Bonus cible (% du fixe)') AS target_bonus_pct, source_id, locator
  FROM app.doc_rows WHERE first_column = 'Grade';
CREATE OR REPLACE VIEW app.training_catalogue AS
  SELECT cells->>'Intitulé' AS title, cells->>'Catégorie' AS category, cells->>'Organisme' AS provider, cells->>'Durée' AS duration,
         cells->>'Obligatoire' = 'Oui' AS mandatory, source_id, locator FROM app.doc_rows WHERE first_column = 'Intitulé';
-- The service role writes here and has no right on HR data.
GRANT USAGE ON SCHEMA app TO chatbot_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO chatbot_app;
GRANT USAGE ON SCHEMA ext TO chatbot_app;
ALTER ROLE chatbot_app SET search_path = app, ext;
