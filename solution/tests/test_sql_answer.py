"""The SQL path with a fake model: no quota used."""
import json, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api import llm
from nl2sql import answer as A
EMP, MGR, HR = ({"employee_id": i, "role": r} for i, r in ((35, "employee"), (25, "manager"), (13, "hr_admin")))

@pytest.fixture
def model(monkeypatch):
    seen = []
    def install(*replies):
        replies = list(replies)
        def fake(messages, **k):
            seen.append(json.dumps(messages, ensure_ascii=False))
            return {"text": json.dumps(replies.pop(0)), "tokens_in": 1, "tokens_out": 1, "model": "fake", "cached": False} if replies else None
        monkeypatch.setattr(llm, "complete", fake); return seen
    return install

def test_value_is_inserted_locally(model):
    seen = model({"sql": "SELECT COUNT(*) AS n FROM employees WHERE termination_date IS NULL", "answer": "Il y a {n} salariés actifs."})
    r = A.answer_sql("Effectif ?", HR)
    assert r["answer"] == "Il y a 195 salariés actifs." and r["sql_result"]["rows"] == [[195]] and "195" not in seen[0]

def test_number_invented_by_the_model_is_ignored(model):
    model({"sql": "SELECT COUNT(*) AS n FROM employees WHERE termination_date IS NULL", "answer": "Il y a 400 salariés."})
    assert A.answer_sql("Effectif ?", HR)["answer"] == "Résultat : 195."

def test_error_is_sent_back_once_then_corrected(model):
    seen = model({"sql": "SELECT salary FROM salaries"}, {"sql": "SELECT base_salary FROM current_salaries WHERE employee_id=:me", "answer": "{base_salary} €"})
    r = A.answer_sql("Mon salaire ?", EMP)
    assert r["answer"].endswith("€") and r["trace"]["attempts"] == 2 and "Column problem" in seen[1]

def test_stops_after_three_attempts(model):
    model(*[{"sql": "DROP TABLE employees"}] * 9); r = A.answer_sql("xyz", HR)
    assert r["answer"] is None and r["trace"]["attempts"] == 3 and r["sql"] is None

@pytest.mark.parametrize("sql", [
    "SELECT s.base_salary FROM current_salaries s JOIN employees e ON e.employee_id=s.employee_id WHERE e.last_name='Dubois'",
    "SELECT AVG(base_salary) FROM current_salaries", "SELECT COUNT(*) FROM leave_requests WHERE employee_id=12",
    "SELECT birth_date FROM employees WHERE last_name='Dubois'", "SELECT AVG(rating) FROM performance_reviews"])
def test_employee_is_refused_not_misinformed(model, sql):
    model({"sql": sql, "answer": "{x}"}); r = A.answer_sql("xyz", EMP)
    assert r["refused"] and r["sql_result"] is None and r["sql"] is None

def test_no_model_uses_identical_example_only(model):
    model(); assert "195" in A.answer_sql("Combien de salariés actifs compte l'entreprise ?", HR)["answer"]
    assert A.answer_sql("Quel est le plafond du télétravail ?", HR)["answer"] is None

def test_employee_id_is_not_sent(model):
    seen = model({"sql": None}); A.answer_sql("Mes congés ?", {"employee_id": 987654, "role": "employee"})
    assert "987654" not in seen[0]

def test_formats():
    assert A.show(70215.0, "fr") == "70 215" and A.show(1.6, "fr") == "1,6" and A.show(2026, "fr") == "2026" and A.show("2022-12-22", "fr") == "22/12/2022"

def test_a_list_with_one_row_keeps_its_introduction():
    from nl2sql.answer import write
    result = {"columns": ["first_name", "last_name", "days"], "rows": [["Ana", "Test", 9]]}
    assert write(result, "Voici les jours restants :", "fr") == "Voici les jours restants :\n- Ana Test : 9"

def test_manager_hears_that_nothing_is_recorded_for_their_own_team(monkeypatch):
    """LEG-09: no review exists for this direct report. Someone outside the team is still refused, and pay always is."""
    from nl2sql import answer as A
    def ask(name, table="performance_reviews", column="rating"):
        first, last = name
        sql = f"SELECT r.{column} FROM {table} r JOIN employees e ON e.employee_id = r.employee_id WHERE e.first_name = '{first}' AND e.last_name = '{last}'"
        monkeypatch.setattr(A, "_draft", lambda m: ({"sql": sql, "answer": "Note : {%s}." % column}, {"tokens_in": 1, "tokens_out": 1, "model": "fake", "text": ""}))
        return A.answer_sql(f"Question sur {first} {last} ?", {"employee_id": 29, "role": "manager"})
    mine = ask(("Amine", "Dubois"))
    assert not mine["refused"] and mine["answer"] == A.TEXT["empty"]["fr"]
    assert ask(("Claire", "Fournier"))["refused"]
    assert ask(("Amine", "Dubois"), "current_salaries", "base_salary")["refused"]

def test_a_city_without_a_site_is_named_not_counted_as_zero():
    user = {"employee_id": 11, "role": "hr_admin"}
    for city, known in (("Casablanca", False), ("Tunis", True)):
        checked, result = A.run_checked(f"SELECT COUNT(*) AS n FROM employees e JOIN sites s ON s.site_id = e.site_id WHERE s.city = '{city}'", user)
        assert ("pas de site" in A._finish(checked, result, "{n}", "fr", user, {}, "")["answer"]) is not known

def test_a_balance_at_a_past_date_says_it_is_todays():
    assert A._past_balance("SELECT 1 FROM leave_balances", "Il reste combien de jours au 30 juin 2026 ?")
    assert not A._past_balance("SELECT 1 FROM leave_balances", "Combien de jours de congés payés me reste-t-il pour 2026 ?")
