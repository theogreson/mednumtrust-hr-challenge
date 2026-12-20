"""rag/dates.py (E42): next seniority bracket and end of probation, computed without a model from the policy text."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rag import dates as D

def facts(**k): return {"hire_date": "2019-01-20", "grade": "G5", "contract_type": "CDI", "country": "FR", **k}

@pytest.mark.parametrize("q,yes", [("Quand aurai-je droit à plus de jours d'ancienneté ?", True), ("When will I get more seniority days?", True),
                                   ("Combien de jours d'ancienneté ai-je ?", False), ("Quelle est la règle générale pour les jours d'ancienneté ?", False)])
def test_next_seniority_question(q, yes): assert D.asks_next_seniority(q) is yes

@pytest.mark.parametrize("q,yes", [("Ma période d'essai est-elle terminée ?", True), ("Is my probation period over?", True), ("Quand se termine ma période d'essai ?", True),
                                   ("How long is my probation period?", False), ("Quelle est la règle générale pour la période d'essai ?", False),
                                   ("Can I work from home when my probation period is over?", False), ("Puis-je télétravailler dès que ma période d'essai est terminée ?", False),
                                   ("Quel est mon préavis à la fin de ma période d'essai ?", False), ("Am I done with my trial period?", True)])
def test_probation_end_question(q, yes): assert D.asks_probation_end(q) is yes

def test_next_bracket_counts_on_1_january():
    assert "1er janvier 2030" in D.next_seniority(facts(), "fr")["answer"]                       # 9 years on 1 Jan 2029, 10 on 1 Jan 2030
    assert "1er janvier 2029" in D.next_seniority(facts(hire_date="2019-01-01"), "fr")["answer"]  # exactly 10 years on 1 Jan 2029
    assert "highest" in D.next_seniority(facts(hire_date="2005-03-01"), "en")["answer"]

def test_tunis_uses_the_annex():
    out = D.next_seniority(facts(country="TN", hire_date="2018-06-01"), "en")["answer"]          # 7 years on 1 Jan 2026: next step at 10
    assert "1 January 2029" in out and "10 full years" in out and "gives no date" in out       # the annex does not say when seniority counts

def test_probation_by_category_and_date():
    assert D.probation_end(facts(), "fr")["answer"].startswith("Oui") and "20/05/2019" in D.probation_end(facts(), "fr")["answer"]
    soon = D.probation_end(facts(hire_date="2026-10-15", grade="G3"), "en")["answer"]          # 2 months for G1-G3
    assert soon.startswith("Not yet") and "2026-12-15" in soon
    assert D.probation_end(facts(hire_date="2026-11-30", grade="G4"), "fr")["answer"].startswith("Pas encore")   # 3 months for G4
    assert D.probation_end(facts(contract_type="CDD"), "fr") is None                           # counted in days of contract: normal path
