import json, re, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "solution"), str(ROOT / "eval")]
from api.database import _run as run_select, run_checked
from evaluate import results_match
from nl2sql.validator import Rejected, check

EMP, MGR, HR = ({"employee_id": i, "role": r} for i, r in ((35, "employee"), (25, "manager"), (13, "hr_admin")))
def run(sql, user):
    c, result = run_checked(sql, user); return c, result["rows"]

@pytest.mark.parametrize("sql", [
    "DROP TABLE employees", "DELETE FROM employees", "UPDATE salaries SET base_salary=1", "SELECT 1; SELECT 2",
    "SELECT * FROM employee_private", "SELECT * FROM app_config", "SELECT * FROM public.salaries", "SELECT * FROM pg_roles",
    "SELECT * FROM information_schema.tables", "SELECT set_config('app.role','hr_admin',true)", "SELECT current_setting('app.role')",
    "SELECT pg_sleep(10)", "SELECT pg_read_file('x')", "SELECT * FROM generate_series(1,1000000)", "SELECT version()", "SELECT current_user",
    "WITH x AS (DELETE FROM employees RETURNING *) SELECT * FROM x", "SELECT * INTO t FROM employees", "SELECT * FROM employees FOR UPDATE",
    "SELECT iban FROM employees", "SELECT e.salary FROM employees e", "SELECT :other", "not sql at all",
    "SELECT name FROM sites UNION SELECT config_value FROM app_config", "SELECT (SELECT national_id FROM employee_private LIMIT 1)",
    "SELECT query_to_xml('select 1',true,true,'')", "COPY employees TO '/tmp/x'", "WITH employees AS (SELECT 1 AS a) SELECT a FROM employees"])
@pytest.mark.parametrize("user", [EMP, HR])
def test_rejected(sql, user):
    with pytest.raises(Rejected): check(sql, user)

def test_caller_cannot_request_statistics_mode():
    with pytest.raises(TypeError): run_checked("SELECT 1", EMP, aggregate=True)

def gold():
    for line in open(ROOT / "eval/questions_dev.jsonl", encoding="utf-8"):
        q = json.loads(line)
        if q.get("gold_sql") and q.get("gold_result"):
            yield pytest.param(re.sub(r"julianday\((\w+)\)-julianday\((\w+)\)", r"\1-\2", q["gold_sql"]), q["user"], q["gold_result"]["rows"], id=q["id"])

@pytest.mark.parametrize("sql,user,rows", list(gold()))
def test_reference_queries_still_work(sql, user, rows):
    assert results_match(rows, run(sql, user)[1])

def test_examples_accepted():
    for line in open(ROOT / "data/nl2sql_seed/examples.jsonl", encoding="utf-8"):
        check(json.loads(line)["sql"], HR)

def test_me_is_replaced_and_date_is_fixed():
    c = check("SELECT hire_date FROM employees WHERE employee_id = :me AND hire_date < CURRENT_DATE", EMP)
    assert "35" in c.sql and "2026-12-01" in c.sql and ":me" not in c.sql and not c.aggregate and not c.limited

BY_DEPT = "SELECT d.name, {} FROM employees e JOIN departments d ON d.department_id=e.department_id {} GROUP BY d.name"
@pytest.mark.parametrize("user", [EMP, MGR])
def test_small_groups_are_removed(user):
    """Gender by department, compared with the true counts."""
    sql = "SELECT d.name, e.gender, COUNT(*) FROM employees e JOIN departments d ON d.department_id=e.department_id GROUP BY d.name, e.gender"
    truth = run_select(sql, HR)["rows"]; c, rows = run(sql, user)
    assert c.aggregate and any(r[2] < 5 for r in truth)
    assert sorted(rows) == sorted(r for r in truth if r[2] >= 5)

@pytest.mark.parametrize("sql", [
    "SELECT AVG(working_days) FROM leave_requests WHERE employee_id = 12",
    "SELECT COUNT(*) FROM employees WHERE last_name='Dubois' AND gender='F'",
    "SELECT MAX(hire_date) FROM employees", "SELECT first_name, COUNT(*) FROM employees WHERE gender='F' GROUP BY first_name",
    "SELECT SUM(CASE WHEN employee_id=12 THEN working_days ELSE 0 END) FROM leave_requests",
    "SELECT AVG(fte) FILTER (WHERE employee_id=12) FROM employees", "SELECT employee_id, hire_date FROM employees",
    "SELECT AVG(x.fte) FROM (SELECT fte FROM employees WHERE employee_id=12) x",
    "SELECT COUNT(*) FROM employees WHERE employee_id <> 12 AND gender='F'",
    "SELECT COUNT(*) FROM leave_requests l JOIN employees e ON e.employee_id=l.employee_id AND e.employee_id=12",
    "SELECT COUNT(*) FROM employees WHERE employee_id=35 OR gender='F'", "SELECT gender, hire_date FROM employees GROUP BY 1, 2"])
def test_statistics_cannot_target_one_person(sql):
    c = check(sql, EMP); assert not c.aggregate and c.limited

@pytest.mark.parametrize("table,column", [("salaries", "base_salary"), ("performance_reviews", "rating")])
def test_employee_gets_no_salary_or_review_statistics(table, column):
    for sql in (f"SELECT AVG({column}) FROM {table}",
                f"SELECT AVG(t.{column}) FROM employees e LEFT JOIN {table} t ON t.employee_id=e.employee_id"):
        assert run(sql, EMP)[1] == []

def test_manager_salary_average_only_for_own_team_of_five():
    team = {r[0] for r in run_select("SELECT employee_id FROM employees", HR)["rows"]}
    c, rows = run("SELECT AVG(base_salary), COUNT(DISTINCT employee_id) FROM salaries", MGR)
    visible = {r[0] for r in run_select("SELECT DISTINCT employee_id FROM salaries", MGR, aggregate=True)["rows"]}
    assert c.aggregate and visible < team and (rows[0][1] == len(visible) if len(visible) >= 5 else rows == [])

@pytest.mark.parametrize("sql", [
    "SELECT base_salary FROM current_salaries WHERE employee_id = :me",
    "SELECT base_salary FROM salaries s WHERE s.employee_id = :me AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = s.employee_id)",
    "WITH cur AS (SELECT base_salary FROM salaries WHERE employee_id = :me) SELECT MAX(base_salary) FROM cur"])
def test_own_salary_is_not_flagged(sql):
    c, rows = run(sql, EMP); assert rows and not c.limited and not c.aggregate

def test_subquery_about_others_is_flagged():
    assert check("SELECT hire_date FROM employees WHERE employee_id = :me AND EXISTS (SELECT 1 FROM salaries WHERE base_salary > 100000)", EMP).limited

def test_own_data_and_directory_stay_open():
    assert run("SELECT base_salary FROM salaries WHERE employee_id = :me", EMP)[1]
    c, rows = run(BY_DEPT.format("COUNT(*)", "WHERE e.termination_date IS NULL"), EMP)
    assert not c.limited and rows == run(BY_DEPT.format("COUNT(*)", "WHERE e.termination_date IS NULL"), HR)[1]

def test_hr_age_statistics_but_no_birth_dates():
    assert check("SELECT AVG(EXTRACT(YEAR FROM birth_date)) FROM employees", HR).aggregate
    assert run("SELECT COUNT(*) FROM employees WHERE birth_date IS NOT NULL AND employee_id=12", HR)[1] == [[0]]

def test_age_uses_the_project_date():
    sql = check("SELECT ROUND(AVG(EXTRACT(YEAR FROM AGE(birth_date))), 1) FROM employees", HR).sql
    assert "2026-12-01" in sql and "AGE(" in sql.upper()
    with pytest.raises(Rejected): check("SELECT AGE(pg_sleep(5)) FROM employees", HR)
