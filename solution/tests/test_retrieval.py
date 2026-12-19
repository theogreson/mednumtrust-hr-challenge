"""Datrics retrieval (S14): no model call, no database."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nl2sql import answer, retrieval as R
from nl2sql.validator import SCHEMA

def test_knowledge_base_is_complete_and_holds_nothing_restricted():
    k = R.knowledge()
    assert len(k["examples"]) == len(answer.examples()) and k["votes"] >= 5
    assert {d["name"] for d in k["documents"]} <= SCHEMA.keys()
    text = R.FILE.read_text(encoding="utf-8")
    assert "employee_private" not in text and "app_config" not in text
    for d in k["documents"]: assert all(d["entities"][e] > 0.5 for e in d["strong_entities"])

def test_what_changes_is_replaced():
    assert R.normalize("Combien de congés pour Emma Ouali à Lyon en 2025 ?", [("emma ouali", "ouali emma", "mnt-0001")]) == "combien de conges pour [person] a [site] en [year] ?"
    assert "[code]" in R.normalize("Solde de MNT-0043")

def test_thresholds_are_ordered_like_the_data():
    c = R.calibrate()
    assert c["intra"]["p50"] > c["inter"]["p95"] and 0 < c["expanded"] < 1 and 0 < c["normalized"] < c["main"] + 0.2

@pytest.mark.parametrize("question, expected", [
    ("How many RTT days do I have left this year?", "leave_balances"), ("Nombre de salariés en activité", "employees"),
    ("How many positions were filled last year?", "job_postings"), ("Salaire moyen des G5", "salaries")])
def test_the_right_example_is_proposed(question, expected):
    assert any(expected in e["tables"] for e in R.find_examples(question)[1])

def test_same_question_is_exact():
    level, found, score = R.find_examples("départs par motif en 2024")
    assert level == "exact" and score == 1 and "termination_reason" in found[0]["sql"]

def test_words_take_over_when_the_search_model_is_missing(monkeypatch):
    def broken(*a, **k): raise RuntimeError("no model")
    monkeypatch.setattr(R, "find_examples", broken); monkeypatch.setattr(answer, "directory", lambda: ())
    level, found, tables, notes = answer.retrieve("Effectif actif par département")
    assert level == "words" and len(found) == 3 and notes == ""

def test_column_notes_never_name_a_restricted_table():
    assert "employee_private" not in R.table_notes(list(SCHEMA))

@pytest.mark.parametrize("question, helped", [("How many people work at the Lyon site?", True), ("Combien de personnes au service client ?", True), ("Effectif par site", False)])
def test_valid_places_are_given_only_when_one_is_named(question, helped):
    assert ("departments.code" in answer._messages(question, "fr", ())[0]["content"].split("Rules:")[1]) is helped
