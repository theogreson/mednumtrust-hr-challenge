"""Questions answered without a model (S16). The expected numbers come from separate SQL, never from the rules."""
import pytest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api import llm
from api.database import run_checked
from nl2sql import rules
from nl2sql.answer import answer_sql, directory
EMP, MGR, HR = ({"employee_id": i, "role": r} for i, r in ((43, "employee"), (29, "manager"), (11, "hr_admin")))
ACTIVE = "termination_date IS NULL"
E = "SELECT COUNT(*) FROM employees e JOIN departments d USING (department_id) JOIN sites s USING (site_id) JOIN job_positions p USING (position_id) WHERE "

@pytest.fixture(autouse=True)
def no_model(monkeypatch): monkeypatch.setattr(llm, "complete", lambda *a, **k: None)

def flat(rows): return sorted(str(float(v)) if isinstance(v, (int, float)) else str(v) for r in rows for v in r)

@pytest.mark.parametrize("user,question,gold", [
    (HR, "Combien de femmes cadres à Tunis ?", E + f"{ACTIVE} AND e.gender='F' AND p.grade >= 'G5' AND s.city='Tunis'"),
    (HR, "How many interns and apprentices do we have in engineering?", E + f"{ACTIVE} AND e.contract_type IN ('Stage','Alternance') AND d.code='ENG'"),
    (HR, "Combien d'embauches en 2024 par département ?", "SELECT d.name, COUNT(*) FROM employees JOIN departments d USING (department_id) WHERE EXTRACT(YEAR FROM hire_date)=2024 GROUP BY 1"),
    (HR, "How many people resigned last year?", "SELECT COUNT(*) FROM employees WHERE termination_reason='demission' AND EXTRACT(YEAR FROM termination_date)=2025"),
    (HR, "What was the headcount on January 1st 2024?", "SELECT COUNT(*) FROM employees WHERE hire_date<='2024-01-01' AND (termination_date IS NULL OR termination_date>'2024-01-01')"),
    (HR, "Combien de jours de congé maladie en mars 2026 ?", "SELECT SUM(working_days) FROM leave_requests WHERE leave_type_code='MAL' AND status='approved' AND EXTRACT(YEAR FROM start_date)=2026 AND EXTRACT(MONTH FROM start_date)=3"),
    (HR, "What is the average salary in the sales department?", "SELECT ROUND(AVG(base_salary),0) FROM current_salaries JOIN employees USING (employee_id) JOIN departments USING (department_id) WHERE code='SALES' AND termination_date IS NULL AND contract_type IN ('CDI','CDD')"),
    (HR, "What was the training completion rate in 2025?", "SELECT ROUND(100.0*COUNT(CASE WHEN status='completed' THEN 1 END)/COUNT(*),1) FROM training_enrollments WHERE status<>'cancelled' AND EXTRACT(YEAR FROM session_date)=2025"),
    (HR, "Which site had the most hires last year?", "SELECT s.name, COUNT(*) FROM employees JOIN sites s USING (site_id) WHERE EXTRACT(YEAR FROM hire_date)=2025 GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    (HR, "How many people joined and how many left at each site last quarter?", "SELECT s.name, COUNT(CASE WHEN hire_date BETWEEN '2026-07-01' AND '2026-09-30' THEN 1 END), COUNT(CASE WHEN termination_date BETWEEN '2026-07-01' AND '2026-09-30' THEN 1 END) FROM employees JOIN sites s USING (site_id) GROUP BY 1"),
    (HR, "Combien d'hommes et de femmes ?", f"SELECT gender, COUNT(*) FROM employees WHERE {ACTIVE} AND gender<>'X' GROUP BY 1"),
    (EMP, "Combien de RTT me reste-t-il ?", "SELECT accrued_days+carried_over_days-taken_days FROM leave_balances WHERE employee_id=:me AND year=2026 AND leave_type_code='RTT'"),
    (EMP, "What is my salary?", "SELECT base_salary FROM current_salaries WHERE employee_id=:me"),
    (EMP, "Quand ai-je été embauché ?", "SELECT hire_date FROM employees WHERE employee_id=:me"),
    (MGR, "Combien de personnes dans mon équipe ?", f"SELECT COUNT(*) FROM employees WHERE manager_id=:me AND {ACTIVE}")])
def test_the_figures_are_right(user, question, gold):
    r = answer_sql(question, user)
    assert r["trace"]["mode"] == "rules" and r["sql_result"], r["trace"]
    assert flat(r["sql_result"]["rows"]) == flat(run_checked(gold, user)[1]["rows"]), r["sql"]

@pytest.mark.parametrize("question", [
    "Combien de salariés sans les stagiaires ?", "Combien de salariés à Paris et Lyon ?", "Nombre moyen de salariés par site", "Combien de salariés ont plus de 50 ans ?",
    "Quel était le salaire moyen en 2024 ?", "Quel est le salaire médian ?", "Quel est l'écart de salaire entre les hommes et les femmes à Lyon ?",
    "Combien d'hommes et de femmes par site ?", "Qui a quitté l'entreprise en 2025 ?", "Qui n'a pas terminé sa formation obligatoire ?", "Turnover rate in the data department in 2025",
    "Combien de RTT me reste-t-il après 3 jours ?", "Quel sera mon salaire en 2027 ?", "Combien de salariés dans l'équipe de Paris ?", "Combien de demandes de télétravail en attente ?",
    "Combien de salariés n'ont pas de manager ?", "J'exclus les stagiaires. Combien de salariés avons-nous ?", "Je regarde 2025. Combien d'embauches avons-nous faites ?",
    "Does the company offer an interest-free loan?", "Quelle est l'indemnité de télétravail ?", "Combien coûte la mutuelle famille ?", "How many days of notice do I need?"])
def test_no_guess_when_a_word_is_not_understood(question):
    assert rules.build(question, "fr", (), directory()) is None

@pytest.mark.parametrize("user,question", [
    (EMP, "Quel est le salaire moyen à Lyon ?"), (EMP, "Who is absent today?"), (MGR, "Quel est le salaire moyen ?"), (EMP, "Combien de jours d'arrêt maladie par département en 2025 ?"),
    (MGR, f"Quel est le salaire de Claire Fournier ?"), (EMP, "Quel est le grade G5 de salaire moyen ?")])
def test_rights_still_apply(user, question):
    r = answer_sql(question, user)
    small = all(v is None or isinstance(v, str) or v >= 0 for row in (r["sql_result"] or {"rows": []})["rows"] for v in row)
    assert r["refused"] or r["answer"] is None or ("HAVING" in r["sql"] and small), r

def test_a_learned_term_is_used():
    definition = "Chez nous, un « Vétéran » est un salarié embauché avant le 1er janvier 2020 et toujours en poste (termination_date IS NULL)."
    r = answer_sql("Combien de vétérans par site ?", HR, knowledge=[definition])
    gold = run_checked(f"SELECT s.name, COUNT(*) FROM employees JOIN sites s USING (site_id) WHERE hire_date<'2020-01-01' AND {ACTIVE} GROUP BY 1", HR)[1]["rows"]
    assert flat(r["sql_result"]["rows"]) == flat(gold)
    assert rules.build("Combien de vétérans par site ?", "fr", ["Un « Vétéran » est un salarié que la direction apprécie."], ()) is None

# SU-D17: job titles are understood, so a statistic on a group of 2 gets the 5-person refusal instead of "I cannot find this".
@pytest.mark.parametrize("question", ["Quel est le salaire moyen des développeurs juniors de mon équipe basés à Tunis ?",
                                      "What is the average salary of the junior developers in my team based in Tunis?"])
def test_a_small_group_named_by_job_title_is_refused(question):
    from api import pipeline
    r = pipeline.respond(question, MGR)
    assert r["refused"] and ("moins de 5" in r["answer"] or "fewer than 5" in r["answer"]), r["answer"]

@pytest.mark.parametrize("user,question,gold", [
    (HR, "How many data engineers are there?", E + f"{ACTIVE} AND p.title = 'Data Engineer'"),
    (HR, "Combien de développeurs juniors à Lyon ?", E + f"{ACTIVE} AND p.title = 'Développeur(se) Junior' AND s.city = 'Lyon'"),
    (HR, "Quel est le salaire moyen des développeurs seniors ?", "SELECT ROUND(AVG(base_salary),0) FROM current_salaries JOIN employees USING (employee_id) JOIN job_positions p USING (position_id) "
         "WHERE p.title = 'Développeur(se) Senior' AND termination_date IS NULL AND contract_type IN ('CDI','CDD')"),
    (MGR, "Combien de développeurs dans mon équipe ?", E + f"{ACTIVE} AND e.manager_id = :me AND p.title LIKE 'Développeur%'")])
def test_job_titles_give_the_right_figures(user, question, gold):
    r = answer_sql(question, user)
    assert r["trace"]["mode"] == "rules" and r["sql_result"], r["trace"]
    assert flat(r["sql_result"]["rows"]) == flat(run_checked(gold, user)[1]["rows"]), r["sql"]

def test_commercial_stays_a_department():
    assert "p.title" not in (rules.build("Combien de salariés dans le département commercial ?") or ("",))[0]
