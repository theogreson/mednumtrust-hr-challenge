"""Follow-up questions without a model: the new value replaces the old one of the same kind. No database needed."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from memory.conversation import merge, rewrite
from api import llm

@pytest.mark.parametrize("first,then,expected", [
    ("Combien de salariés actifs à Lyon ?", "Et à Tunis ?", "Combien de salariés actifs à Tunis ?"),
    ("How many active employees are there in Lyon?", "And in Tunis?", "How many active employees are there in Tunis?"),
    ("Combien d'embauches en 2024 ?", "Et en 2025 ?", "Combien d'embauches en 2025 ?"),
    ("Combien d'embauches en 2025 ?", "Et les départs ?", "Combien de départs en 2025 ?"),
    ("Combien de jours de congés me reste-t-il ?", "Et les RTT ?", "Combien de jours de RTT me reste-t-il ?"),
    ("How many vacation days do I have left?", "and RTT?", "How many RTT do I have left?"),
    ("Quel est le salaire moyen du grade G5 ?", "Et du G6 ?", "Quel est le salaire moyen du grade G6 ?"),
    ("Combien de salariés dans le département DATA ?", "Et pour la Finance ?", "Combien de salariés dans le département Finance ?"),
    ("Qui est absent en décembre 2026 ?", "Et en janvier 2027 ?", "Qui est absent en janvier 2027 ?"),
    ("Combien de femmes à Paris ?", "Et d'hommes à Lyon ?", "Combien de hommes à Lyon ?")])
def test_the_new_value_takes_the_place_of_the_old_one(first, then, expected): assert merge(first, then) == expected

@pytest.mark.parametrize("first,then", [
    ("Combien de salariés actifs à Lyon ?", "Et leur salaire moyen ?"), ("Quel est le plafond pour un hôtel à Paris ?", "Et pour un repas ?"),
    ("Combien de salariés à Lyon et à Tunis ?", "Et à Paris ?"), ("Quel est le plafond d'un hôtel ?", "Et à Lyon ?"),
    ("Combien d'embauches en 2024 ?", "Et pas en 2025 ?"), ("Combien de jours pour un mariage ?", "Et pour un décès ?")])
def test_no_guess_when_something_else_changes(first, then): assert merge(first, then) is None

def test_rewrite_uses_it_only_without_a_model(monkeypatch):
    monkeypatch.setattr(llm, "complete", lambda *a, **k: None)
    assert rewrite("Et à Tunis ?", ["Combien de salariés à Lyon ?"]) == ("Combien de salariés à Tunis ?", {"mode": "merged"})
    assert rewrite("Et pour un repas ?", ["Plafond d'un hôtel ?"])[1]["mode"] == "joined"
    monkeypatch.setattr(llm, "complete", lambda *a, **k: {"text": "Combien de salariés travaillent à Tunis ?", "model": "m", "tokens_in": 1, "tokens_out": 1})
    assert rewrite("Et à Tunis ?", ["Combien de salariés à Lyon ?"])[1]["mode"] == "model"

# ---------- needs the database ----------
def test_the_same_person():
    from memory.conversation import about_same_person as same
    assert same("Quel est l'e-mail de Claire Fournier ?", "Et son manager ?") == "Quel est le manager de Claire Fournier ?"
    assert same("What is Claire Fournier's job title?", "and her manager?") == "What is the manager of Claire Fournier?"
    assert same("Combien de salariés à Lyon ?", "Et son manager ?") is None

def test_a_refused_person_stays_refused(monkeypatch):
    from api import pipeline
    from memory import conversation
    monkeypatch.setattr(llm, "complete", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "history", lambda *a: ["Quel est l'e-mail de Claire Fournier ?"])
    out = pipeline.respond("Et son salaire ?", {"employee_id": 43, "role": "employee"}, "s"); assert out["refused"] and out["sql_result"] is None

@pytest.mark.parametrize("message,words", [("Merci !", "assistant RH"), ("Bonjour", "assistant RH"), ("Thanks a lot!", "HR assistant"), ("Hello", "HR assistant")])
def test_small_talk(message, words):
    from api import pipeline
    out = pipeline.respond(message, {"employee_id": 43, "role": "employee"}); assert words in out["answer"] and not out["refused"]
