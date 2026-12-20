"""The SQL path with a fake model: no quota used."""
import json, re, sys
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

# --- Blind test 2: past dates, team blocks, one row per day ---
def _drafts(monkeypatch, *sqls):
    import json as j
    from nl2sql import answer
    left = list(sqls)
    monkeypatch.setattr(A.llm, "complete", lambda *a, **k: {"text": j.dumps({"sql": left.pop(0), "answer": ""}), "tokens_in": 0, "tokens_out": 0, "model": "test"})
    return answer

def test_past_date_is_not_todays_staff(monkeypatch):
    a = _drafts(monkeypatch, "SELECT COUNT(*) AS n FROM employees WHERE termination_date IS NULL",
                "SELECT COUNT(*) AS n FROM employees WHERE hire_date <= '2026-06-30' AND (termination_date IS NULL OR termination_date > '2026-06-30')")
    r = a.answer_sql("Combien de salariés actifs au 30 juin 2026 ?", {"employee_id": 11, "role": "hr_admin"})
    assert r["trace"]["attempts"] == 2 and r["sql_result"]["rows"] == [[173]]

def test_todays_staff_is_kept_without_a_past_date(monkeypatch):
    from nl2sql.answer import _todays_staff
    sql = "SELECT COUNT(*) FROM employees WHERE termination_date IS NULL"
    assert not _todays_staff(sql, "Combien de salariés actifs avons-nous ?")
    assert not _todays_staff(sql, "Il reste combien de jours de congé en moyenne dans mon équipe, au 30 juin 2026 ?")
    assert _todays_staff(sql, "How many active employees did we have on June 30, 2026?")

def test_open_block_in_a_team_query_is_corrected(monkeypatch):
    opened = ("WITH team AS (SELECT employee_id FROM employees WHERE manager_id = :me), days AS (SELECT l.employee_id, SUM(l.working_days) AS n FROM leave_requests l "
              "GROUP BY l.employee_id) SELECT COUNT(*) AS n FROM team t JOIN days d ON d.employee_id = t.employee_id")
    closed = "SELECT COUNT(DISTINCT l.employee_id) AS n FROM leave_requests l JOIN employees e ON e.employee_id = l.employee_id WHERE e.manager_id = :me"
    a = _drafts(monkeypatch, opened, closed)
    r = a.answer_sql("Combien de personnes de mon équipe ont posé un congé ?", {"employee_id": 29, "role": "manager"})
    assert not r["refused"] and "manager_id = :me" in r["trace"]["errors"][0]
    a = _drafts(monkeypatch, opened, opened, opened)      # never corrected: still refused
    assert a.answer_sql("Combien de personnes de mon équipe ont posé un congé ?", {"employee_id": 29, "role": "manager"})["refused"]

def test_days_without_anybody_and_hidden_for_employees(monkeypatch):
    daily = ("SELECT d.day, (SELECT COUNT(DISTINCT l.employee_id) FROM leave_requests l JOIN employees e ON e.employee_id = l.employee_id WHERE {} l.status = 'approved' "
             "AND l.start_date <= d.day AND l.end_date >= d.day) AS on_leave FROM (VALUES (DATE '2026-06-24'), (DATE '2026-06-25')) AS d(day) ORDER BY d.day")
    a = _drafts(monkeypatch, daily.format("e.manager_id = :me AND"))
    assert a.answer_sql("Combien de personnes en congé chaque jour ?", {"employee_id": 29, "role": "manager"})["sql_result"]["rows"] == [["2026-06-24", 3], ["2026-06-25", 1]]
    a = _drafts(monkeypatch, daily.format(""))
    assert a.answer_sql("Combien de personnes en congé chaque jour ?", {"employee_id": 43, "role": "employee"})["refused"]

def test_missing_reviews_say_which_years_exist(monkeypatch):
    a = _drafts(monkeypatch, "SELECT COUNT(*) AS n, AVG(rating) AS m FROM performance_reviews WHERE review_year = 2026 GROUP BY review_year")
    assert "2023, 2024, 2025" in a.answer_sql("Note moyenne des évaluations 2026 ?", {"employee_id": 11, "role": "hr_admin"})["answer"]

def test_sentence_names_months_and_values():
    from nl2sql.answer import write
    assert "- mai : 15" in write({"columns": ["month", "days"], "rows": [[5, 15], [6, 25]]}, "", "fr")
    assert write({"columns": ["first_half", "second_half"], "rows": [[5, 4]]}, "", "en") == "Result: first half 5, second half 4."

# ---------- strict review R1, R2, R17: figures that are false or that reveal one person ----------
COMPANY = "SELECT ROUND(AVG(s.base_salary), 1) AS average_salary FROM current_salaries s JOIN employees e ON e.employee_id = s.employee_id WHERE e.contract_type IN ('CDI','CDD')"
def model_writes(monkeypatch, *queries):
    """The model answers with these queries, one after the other."""
    left = list(queries)
    monkeypatch.setattr(A.llm, "complete", lambda *a, **k: {"text": json.dumps({"sql": left.pop(0) if len(left) > 1 else left[0], "answer": "It is {average_salary}."}),
                                                                 "model": "m", "tokens_in": 1, "tokens_out": 1, "cached": False})

@pytest.mark.parametrize("manager", [29, 25])
def test_company_average_salary_is_refused_to_a_manager(monkeypatch, manager):
    user = {"employee_id": manager, "role": "manager"}
    model_writes(monkeypatch, COMPANY)
    out = A.answer_sql("Average salary in the company", user, "en")
    assert out["refused"] and "your own team" in out["answer"] and out["sql_result"] is None and not re.search(r"\d", out["answer"])
    monkeypatch.setattr(A.llm, "complete", lambda *a, **k: None)
    out = A.answer_sql("Average salary in the company", user, "en"); assert out["refused"] or out["answer"] is None

def test_team_average_is_corrected_when_the_model_forgets_the_team(monkeypatch):
    model_writes(monkeypatch, COMPANY, COMPANY + " AND e.manager_id = :me")
    out = A.answer_sql("What is the average salary of my team?", {"employee_id": 29, "role": "manager"}, "en")
    # Only 4 of the 10 reports of employee 29 have a CDI or CDD, so the corrected query is still too small to show.
    assert out["trace"]["attempts"] == 2 and "fewer than 5" in out["answer"]

def test_hr_without_a_team_is_told_so(monkeypatch):
    monkeypatch.setattr(A.llm, "complete", lambda *a, **k: None)
    for q, lang, words in (("Moyenne des salaires de mon équipe", "fr", "ne vous est rattachée"), ("Average salary of my team", "en", "Nobody reports")):
        out = A.answer_sql(q, {"employee_id": 11, "role": "hr_admin"}, lang); assert words in (out["answer"] or ""), out

def test_records_of_the_team_are_not_shown_as_company_records(monkeypatch):
    model_writes(monkeypatch, "SELECT MAX(taken_days) AS average_salary FROM leave_balances WHERE year = 2026")
    assert A.answer_sql("Highest number of leave days taken in the company", {"employee_id": 29, "role": "manager"}, "en")["refused"]

# ---------- found with hard_questions_3.jsonl: places without a site ----------
SICK = "SELECT s.country, COUNT(*) AS n FROM employees e JOIN sites s ON s.site_id = e.site_id WHERE s.country IN ({}) GROUP BY s.country"
HR11 = {"employee_id": 11, "role": "hr_admin"}
def test_country_names_are_corrected_to_codes(monkeypatch):
    model_writes(monkeypatch, SICK.format("'France', 'Allemagne'"), SICK.format("'FR', 'DE'"))
    out = A.answer_sql("Combien de salariés en France et en Allemagne ?", HR11, "fr")
    assert out["trace"]["attempts"] == 2 and "FR, n 160" in out["answer"] and "pas de site pour « DE »" in out["answer"]

def test_one_known_and_one_unknown_city(monkeypatch):
    model_writes(monkeypatch, "SELECT s.city, COUNT(*) AS n FROM employees e JOIN sites s ON s.site_id = e.site_id WHERE s.city IN ('Paris', 'Berlin') GROUP BY s.city")
    out = A.answer_sql("Combien de salariés au site de Paris et à celui de Berlin ?", HR11, "fr")
    assert re.search(r"Paris, n \d+", out["answer"]) and "pas de site pour « Berlin »" in out["answer"]
    model_writes(monkeypatch, "SELECT COUNT(*) AS n FROM employees e JOIN sites s ON s.site_id = e.site_id WHERE s.city = 'Berlin'")
    assert A.answer_sql("Combien de salariés à Berlin ?", HR11, "fr")["answer"].startswith("MedNumTrust n'a pas de site à Berlin")

@pytest.mark.parametrize("question,place", [("Quel est le turnover du site de Paris et de celui de Berlin ?", "Berlin"), ("Soldes des employés du site de Londres", "Londres"),
    ("Absences en France et en Allemagne ?", "Allemagne"), ("Turnover of the office in Madrid?", "Madrid")])
def test_a_place_without_a_site_is_named(question, place): assert f"« {place} »" in A.place_without_site(question, "fr")

@pytest.mark.parametrize("question", ["Effectif du site de Paris et de celui de Lyon ?", "Le salaire de Claire Fournier est-il supérieur à celui de Mariem ?".replace("celui de Mariem", "la moyenne"), "Absences en France ?", "Combien de RTT ?"])
def test_known_places_are_left_alone(question): assert A.place_without_site(question, "fr") is None

def test_a_department_code_used_as_a_name_is_corrected(monkeypatch):
    q = "SELECT COUNT(*) AS n FROM employees e JOIN departments d ON d.department_id = e.department_id WHERE d.{} = 'ENG' GROUP BY d.name"
    model_writes(monkeypatch, q.format("name"), q.format("code"))
    out = A.answer_sql("How many people in ENG?", HR11, "en"); assert out["trace"]["attempts"] == 2 and out["sql_result"]["rows"]

# ---------- the public pay grid is never refused (README 3.6), whatever the model writes ----------
PAID = "SELECT MIN(s.base_salary) AS min_salary, MAX(s.base_salary) AS max_salary FROM current_salaries s JOIN employees e ON e.employee_id = s.employee_id JOIN job_positions p ON p.position_id = e.position_id WHERE p.grade = 'G5'"
GRID = "SELECT min_salary, max_salary FROM salary_grid WHERE grade = 'G5'"
GRID_USERS = [{"employee_id": 43, "role": "employee"}, {"employee_id": 29, "role": "manager"}]

@pytest.mark.parametrize("user", GRID_USERS)
def test_pay_grid_query_on_real_salaries_is_corrected(monkeypatch, user):
    model_writes(monkeypatch, PAID, GRID); out = A.answer_sql("Quelle est la fourchette de salaire du grade G5 ?", user, "fr")
    assert not out["refused"] and out["sql_result"]["rows"] == [[46000, 64000]]

@pytest.mark.parametrize("user", GRID_USERS)
@pytest.mark.parametrize("q", ["Quelle est la fourchette de salaire du grade G5 ?", "What is the salary range for grade G5?"])
def test_pay_grid_is_read_directly_when_the_model_insists(monkeypatch, user, q):
    from api import pipeline
    model_writes(monkeypatch, PAID); writes_sql = A.llm.complete
    monkeypatch.setattr(A.llm, "complete", lambda messages, **k: writes_sql() if "PostgreSQL" in messages[0]["content"] else None)
    out = pipeline.respond(q, user)
    assert not out["refused"] and "46" in out["answer"] and out["sql_result"]["rows"] == [["G5", 46000, 64000]]

@pytest.mark.parametrize("q", ["Quel est le salaire moyen du grade G5 ?", "Average salary of grade G5", "Fourchette des salaires réels de mes collègues G5 ?", "Who earns the maximum salary in G5?", "Quel est le salaire de Claire Fournier ?"])
def test_real_pay_is_not_the_grid(monkeypatch, q):
    assert not A.public_grid(q)
    from api import pipeline
    model_writes(monkeypatch, PAID); out = pipeline.respond(q, GRID_USERS[0]); assert out["refused"] and out["sql_result"] is None

def test_grid_words_with_a_name_stay_refused(monkeypatch):
    from api import pipeline
    model_writes(monkeypatch, PAID); out = pipeline.respond("Quelle est la fourchette de salaire de Claire Fournier ?", GRID_USERS[0]); assert out["sql_result"] is None and "46" not in out["answer"] or out["refused"]

@pytest.mark.parametrize("q,there", [("Qui dans mon équipe sera absent en décembre 2026 (congés validés ou en attente) ?", True), ("Who is away next week?", True),
    ("Combien de congés payés me reste-t-il ?", False), ("Combien de salariés absents pour maladie en 2025 ?", False),
    ("Are we actually off between Christmas and New Year's?", False), ("Am I off on 2 January?", False), ("Who is off today?", True), ("Do we have anyone off this week?", True)])
def test_absent_means_every_kind_of_leave(q, there): assert ("any kind of leave" in A._messages(q, "fr", ())[0]["content"]) == there

def test_absence_limited_to_paid_leave_is_corrected(monkeypatch):
    q = "SELECT DISTINCT e.first_name, e.last_name FROM employees e JOIN leave_requests l ON l.employee_id = e.employee_id WHERE e.manager_id = :me{} AND l.start_date <= '2026-12-31' AND l.end_date >= '2026-12-01'"
    model_writes(monkeypatch, q.format(" AND l.leave_type_code = 'CP'"), q.format(""))
    out = A.answer_sql("Qui dans mon équipe sera absent en décembre 2026 (congés validés ou en attente) ?", {"employee_id": 25, "role": "manager"}, "fr")
    assert out["trace"]["attempts"] == 2 and "leave_type_code" not in out["sql"] and len(out["sql_result"]["rows"]) > 1

def test_birth_date_listed_for_nothing_does_not_refuse_hr(monkeypatch):      # E53
    q = ("WITH c AS (SELECT e.department_id, {}s.base_salary FROM employees e JOIN current_salaries s ON s.employee_id = e.employee_id) "
         "SELECT ROUND(AVG(c.base_salary)) AS a FROM c JOIN departments d ON d.department_id = c.department_id WHERE d.code = 'DATA'")
    r = _drafts(monkeypatch, q.format("e.birth_date, "), q.format("")).answer_sql("Quel est le salaire moyen du département DATA ?", HR11)
    assert not r["refused"] and r["trace"]["attempts"] == 2 and r["sql_result"]["rows"][0][0]
    # It stays refused when the model insists, and when the question is about somebody's age or birth.
    assert _drafts(monkeypatch, *[q.format("e.birth_date, ")] * 3).answer_sql("Quel est le salaire moyen du département DATA ?", HR11)["refused"]
    one = "SELECT birth_date FROM employees WHERE employee_id = 43"
    for question in ("Quelle est la date de naissance de Salma Nguyen ?", "Quel âge a Salma Nguyen ?", "When was Salma Nguyen born?"):
        r = _drafts(monkeypatch, one).answer_sql(question, HR11)
        assert r["refused"] and r["trace"]["attempts"] == 1
