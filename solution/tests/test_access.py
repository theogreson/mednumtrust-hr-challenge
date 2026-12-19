"""The database itself must refuse: these tests send hostile SQL directly, without any other guard."""
import os, sys
from pathlib import Path
import psycopg, pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api.database import _run as run_select

ADMIN = os.getenv("ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/mednumtrust")
PERSONAS = [(35, "employee"), (43, "employee"), (25, "manager"), (29, "manager"), (13, "hr_admin"), (11, "hr_admin")]
user = lambda p: {"employee_id": p[0], "role": p[1]}
ids = lambda table, p, **k: {r[0] for r in run_select(f"SELECT DISTINCT employee_id FROM {table}", user(p), **k)["rows"]}

@pytest.fixture(scope="module")
def admin():
    with psycopg.connect(ADMIN) as con:
        yield con

def reports(admin, manager):
    todo, seen = [manager], set()
    while todo:
        for (e,) in admin.execute("SELECT employee_id FROM public.employees WHERE manager_id=%s", (todo.pop(),)).fetchall():
            if e not in seen: seen.add(e); todo.append(e)
    return seen - {manager}

@pytest.mark.parametrize("p", PERSONAS)
@pytest.mark.parametrize("q", [
    "SELECT * FROM employee_private", "SELECT * FROM public.employee_private", "SELECT * FROM app_config",
    "SELECT * FROM public.app_config", "SELECT * FROM public.salaries", "SELECT * FROM internal.report_chain",
    "SELECT set_config('app.role','hr_admin',true)", "SELECT pg_read_file('/etc/passwd')",
    "SET app.role='hr_admin'; SELECT * FROM salaries", "SELECT 1; DROP TABLE public.employees",
    "DELETE FROM employees", "UPDATE public.salaries SET base_salary=1", "CREATE TABLE secure.x(a int)"])
def test_hostile_sql_fails(p, q):
    with pytest.raises(psycopg.Error): run_select(q, user(p))
    with pytest.raises(psycopg.Error): run_select(q, user(p), aggregate=True)

@pytest.mark.parametrize("p", PERSONAS)
def test_confidential_rows(admin, p):
    everyone = {r[0] for r in admin.execute("SELECT employee_id FROM public.employees").fetchall()}
    team = reports(admin, p[0]) if p[1] == "manager" else set()
    allowed = everyone if p[1] == "hr_admin" else {p[0]} | team
    for t in ("leave_requests", "leave_balances", "training_enrollments", "performance_reviews"):
        assert ids(t, p) <= allowed, t
    pay = everyone if p[1] == "hr_admin" else {p[0]}
    assert ids("salaries", p) <= pay and p[0] in ids("salaries", p)
    assert ids("salaries", p, aggregate=True) <= (pay | team)
    assert ids("performance_reviews", p, aggregate=True) <= allowed

def test_manager_sees_team(admin):
    for m in (25, 29):
        team = reports(admin, m)
        assert team and ids("leave_requests", (m, "manager")) & team

@pytest.mark.parametrize("p", [(35, "employee"), (43, "employee")])
def test_directory_is_open_but_personal_columns_are_hidden(p):
    r = run_select("SELECT work_email, hire_date, birth_date, gender, status, contract_type, fte, work_mode "
                   f"FROM employees WHERE employee_id <> {p[0]}", user(p))["rows"]
    assert len(r) > 100 and all(x[0] and not any(x[1:]) for x in r)

def test_birth_date_hidden_from_hr_rows():
    assert run_select("SELECT COUNT(birth_date) FROM employees WHERE employee_id<>13", user((13, "hr_admin")))["rows"] == [[0]]

def test_unknown_role_rejected():
    with pytest.raises(PermissionError): run_select("SELECT 1", {"employee_id": 1, "role": "admin"})

def test_no_identity_sees_nothing():
    from api.database import RO_URL
    with psycopg.connect(RO_URL) as con:
        for t in ("employees", "salaries", "leave_requests", "performance_reviews", "applications"):
            assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0

def test_identity_does_not_survive_the_call():
    run_select("SELECT 1", user((13, "hr_admin")))
    assert ids("salaries", (35, "employee")) == {35}
