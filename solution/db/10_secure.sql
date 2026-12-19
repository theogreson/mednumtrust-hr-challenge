-- Access control in the data layer.
-- The chatbot role can only read the views in schema "secure". They filter rows with two
-- transaction settings written by the API from the authenticated user, never from the message:
--   app.employee_id, app.role   (missing or unknown value = nothing confidential is visible)
--   app.mode = 'aggregate'      set only after the SQL validator has proved that the query returns
--                               aggregates; the API then also checks that each group has >= 5 people.
DROP SCHEMA IF EXISTS secure CASCADE;
DROP SCHEMA IF EXISTS internal CASCADE;
CREATE SCHEMA secure;
CREATE SCHEMA internal;

CREATE FUNCTION internal.uid() RETURNS integer LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.employee_id', true), '')::integer $$;
CREATE FUNCTION internal.urole() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT COALESCE(current_setting('app.role', true), '') $$;
CREATE FUNCTION internal.agg() RETURNS boolean LANGUAGE sql STABLE AS
$$ SELECT COALESCE(current_setting('app.mode', true), '') = 'aggregate'
          AND COALESCE(current_setting('app.role', true), '') IN ('employee', 'manager', 'hr_admin') $$;

-- Direct and indirect reports of every manager.
CREATE TABLE internal.report_chain AS
WITH RECURSIVE c(manager_id, employee_id) AS (
  SELECT manager_id, employee_id FROM public.employees WHERE manager_id IS NOT NULL
  UNION
  SELECT c.manager_id, e.employee_id FROM c JOIN public.employees e ON e.manager_id = c.employee_id
) SELECT manager_id, employee_id FROM c WHERE manager_id <> employee_id;
ALTER TABLE internal.report_chain ADD PRIMARY KEY (manager_id, employee_id);

CREATE FUNCTION internal.is_report(eid integer) RETURNS boolean LANGUAGE sql STABLE AS
$$ SELECT internal.urole() = 'manager' AND EXISTS (
     SELECT 1 FROM internal.report_chain r WHERE r.manager_id = internal.uid() AND r.employee_id = eid) $$;
-- Own record, a manager's report, or hr_admin.
CREATE FUNCTION internal.can_see(eid integer) RETURNS boolean LANGUAGE sql STABLE AS
$$ SELECT internal.urole() IN ('employee', 'manager', 'hr_admin')
          AND (eid = internal.uid() OR internal.urole() = 'hr_admin' OR internal.is_report(eid)) $$;

-- Reference data, open to every employee.
CREATE VIEW secure.sites         AS SELECT * FROM public.sites;
CREATE VIEW secure.departments   AS SELECT * FROM public.departments;
CREATE VIEW secure.job_positions AS SELECT * FROM public.job_positions;
CREATE VIEW secure.salary_grid   AS SELECT * FROM public.salary_grid;
CREATE VIEW secure.leave_types   AS SELECT * FROM public.leave_types;
CREATE VIEW secure.trainings     AS SELECT * FROM public.trainings;
CREATE VIEW secure.job_postings  AS SELECT * FROM public.job_postings;

-- Directory columns for everyone; the other columns are NULL unless the user may see them.
-- Former employees are hidden from people who cannot see their record.
CREATE VIEW secure.employees WITH (security_barrier) AS
SELECT e.employee_id, e.employee_code, e.first_name, e.last_name, e.work_email,
       CASE WHEN v.ok THEN e.gender END AS gender,
       CASE WHEN internal.agg() OR e.employee_id = internal.uid() THEN e.birth_date END AS birth_date,
       CASE WHEN v.ok THEN e.hire_date END AS hire_date,
       CASE WHEN v.ok THEN e.termination_date END AS termination_date,
       CASE WHEN v.ok THEN e.termination_reason END AS termination_reason,
       CASE WHEN v.ok THEN e.contract_type END AS contract_type,
       e.department_id, e.position_id, e.manager_id, e.site_id,
       CASE WHEN v.ok THEN e.work_mode END AS work_mode,
       CASE WHEN v.ok THEN e.fte END AS fte,
       CASE WHEN v.ok THEN e.status END AS status
FROM public.employees e
CROSS JOIN LATERAL (SELECT internal.agg() OR internal.can_see(e.employee_id) AS ok) v
WHERE internal.urole() IN ('employee', 'manager', 'hr_admin') AND (v.ok OR e.termination_date IS NULL);

CREATE VIEW secure.leave_requests WITH (security_barrier) AS
SELECT * FROM public.leave_requests t WHERE internal.agg() OR internal.can_see(t.employee_id);
CREATE VIEW secure.leave_balances WITH (security_barrier) AS
SELECT * FROM public.leave_balances t WHERE internal.agg() OR internal.can_see(t.employee_id);
CREATE VIEW secure.training_enrollments WITH (security_barrier) AS
SELECT * FROM public.training_enrollments t WHERE internal.agg() OR internal.can_see(t.employee_id);
CREATE VIEW secure.applications WITH (security_barrier) AS
SELECT * FROM public.applications WHERE internal.agg() OR internal.urole() = 'hr_admin';

-- Reviews and salaries are never opened company-wide by aggregate mode.
CREATE VIEW secure.performance_reviews WITH (security_barrier) AS
SELECT * FROM public.performance_reviews t WHERE internal.can_see(t.employee_id);
CREATE VIEW secure.salaries WITH (security_barrier) AS
SELECT * FROM public.salaries t
WHERE internal.urole() IN ('employee', 'manager', 'hr_admin')
  AND (t.employee_id = internal.uid() OR internal.urole() = 'hr_admin'
       OR (internal.agg() AND internal.is_report(t.employee_id)));

-- Rule R4 in one place: the salary in force on the reference date. Built on the filtered view above.
CREATE VIEW secure.current_salaries WITH (security_barrier) AS
SELECT DISTINCT ON (employee_id) employee_id, base_salary, bonus_target_pct, effective_date
FROM secure.salaries WHERE effective_date <= DATE '2026-12-01' ORDER BY employee_id, effective_date DESC;

-- Role rights. employee_private and app_config have no view at all.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, chatbot_ro;
GRANT USAGE ON SCHEMA secure TO chatbot_ro;
GRANT USAGE ON SCHEMA internal TO chatbot_ro;      -- functions only, no table rights
GRANT SELECT ON ALL TABLES IN SCHEMA secure TO chatbot_ro;
ALTER FUNCTION internal.is_report(integer) SECURITY DEFINER SET search_path = pg_catalog;
-- A SELECT must not be able to change its own identity settings.
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
ALTER ROLE chatbot_ro SET search_path = secure;
ALTER ROLE chatbot_ro SET default_transaction_read_only = on;
ALTER ROLE chatbot_ro SET statement_timeout = '5s';
