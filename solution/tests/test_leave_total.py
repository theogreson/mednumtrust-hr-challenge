"""Total yearly leave (base + seniority) and questions that ask for "the figures" without a subject."""
import sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from api import llm, pipeline
from api.router import full_leave_right, no_subject
from rag import leave
FR = {"country": "FR", "fte": 1.0}

@pytest.fixture
def no_model(monkeypatch): monkeypatch.setattr(llm, "complete", lambda *a, **k: None)

@pytest.mark.parametrize("m", [
    "À combien de jours de congés ai-je droit au total avec mon ancienneté ?", "Combien de jours de congés payés ai-je par an ?",
    "J'ai droit à combien de CP en tout cette année ?", "How many days of annual leave am I entitled to, seniority included?",
    "What is my total paid leave entitlement per year?", "Quel est mon droit annuel à congés payés, ancienneté comprise ?"])
def test_total_right_is_recognised(m): assert full_leave_right(m)

@pytest.mark.parametrize("m", [
    "Ai-je droit à des jours de congés supplémentaires d'ancienneté cette année ?", "Am I entitled to extra seniority leave days this year?",
    "Combien de jours de congés payés me reste-t-il pour 2026 ?", "Combien de jours de congés ai-je pris au total en 2026 ?", "Combien de jours de RTT ai-je par an ?",
    "Combien de jours de congé ai-je pour mon mariage ?", "How long is maternity leave?", "How many vacation days do I have left in total?",
    "Combien de jours de congés au total pour mon équipe ?", "À combien de jours de congés aurai-je droit au total l'année prochaine ?",
    "How many days of paid leave do employees get per year?", "Combien de demandes de congés ai-je au total ?", "Puis-je reporter tous mes congés payés par an ?"])
def test_other_leave_questions_keep_their_path(m): assert not full_leave_right(m)

@pytest.mark.parametrize("hired,total,extra", [
    ("2025-06-01", 25, 0), ("2021-01-02", 25, 0), ("2021-01-01", 26, 1), ("2016-01-02", 26, 1), ("2016-01-01", 27, 2), ("2011-01-02", 27, 2), ("2011-01-01", 28, 3), ("1999-03-01", 28, 3)])
def test_seniority_brackets_count_on_1_january(hired, total, extra):
    r = leave.total_leave({**FR, "hire_date": hired}, "fr")
    assert f"droit à {total} jours ouvrés" in r["answer"] and f"25 jours de base + {extra} jour" in r["answer"]
    assert [s["locator"] for s in r["sources"]] == ["p.1 §1", "p.1 §2"]

@pytest.mark.parametrize("hired,total", [("2024-04-19", 18), ("2021-01-02", 18), ("2021-01-01", 19), ("2016-01-01", 20)])
def test_tunis_has_its_own_rule(hired, total):
    r = leave.total_leave({"country": "TN", "fte": 1.0, "hire_date": hired}, "fr")
    assert f"droit à {total} jours ouvrables" in r["answer"] and [s["locator"] for s in r["sources"]] == ["p.2 §7"]

def test_special_cases_are_said():
    assert "temps partiel" in leave.total_leave({**FR, "fte": 0.8, "hire_date": "2019-05-03"}, "fr")["answer"]
    assert "proportional" in leave.total_leave({**FR, "hire_date": "2026-09-30"}, "en")["answer"]
    assert leave.total_leave({**FR}, "fr") is None

def test_figures_come_from_the_policy(monkeypatch):
    """Another policy text gives another total; a text without the figures gives no total instead of an old one."""
    real = leave._passages()
    monkeypatch.setattr(leave, "_passages", lambda: [{**p, "content": p["content"].replace("25 jours ouvrés", "27 jours ouvrés")} for p in real])
    assert "droit à 28 jours" in leave.total_leave({**FR, "hire_date": "2019-05-03"}, "fr")["answer"]
    monkeypatch.setattr(leave, "_passages", lambda: [p for p in real if "§1" not in p["locator"]])
    assert leave.total_leave({**FR, "hire_date": "2019-05-03"}, "fr") is None

@pytest.mark.parametrize("employee,total", [(43, 26), (29, 26), (11, 26), (5, 27), (25, 25), (13, 18), (32, 19)])
def test_total_for_real_employees(no_model, employee, total):
    r = pipeline.respond("À combien de jours de congés ai-je droit au total avec mon ancienneté ?", {"employee_id": employee, "role": "employee"})
    assert f"droit à {total} jours" in r["answer"] and r["sources"] and not r["refused"]

@pytest.mark.parametrize("m,lang", [("Donne-moi les chiffres.", "fr"), ("Give me the numbers", "en"), ("Can I get the stats for May?", "en"),
                                    ("Montre-moi les derniers chiffres stp", "fr"), ("Quelles sont les statistiques de 2026 ?", "fr")])
def test_figures_without_a_subject_get_a_question_back(m, lang):
    r = pipeline.respond(m, {"employee_id": 43, "role": "employee"})         # decided by rules: the same with or without a model
    assert r["needs_clarification"] and r["answer"] == pipeline.TEXT["figures"][lang] and not r["sources"]

@pytest.mark.parametrize("m", [
    "Donne-moi les chiffres du turnover", "Give me the headcount numbers", "Quel est le nombre de salariés ?", "Quel est le numéro d'urgence interne ?",
    "Quelles données avez-vous sur moi ?", "Combien de CP ?", "Quels sont les chiffres de l'absentéisme ?", "What is the company's policy on unpaid leave?"])
def test_questions_with_a_subject_do_not(m): assert not no_subject(m)
