import json, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from api import llm
from guardrails.input import plain
from ingestion.parse import documents
from rag import answer as R
from rag.search import _has_embeddings, search

@pytest.fixture(scope="module")
def docs(): return {m["source_id"].split("/")[-1]: (m, "\n".join(s["title"] + "\n" + s["text"] for s in ss), n) for m, ss, n in documents()}

def test_hidden_instructions_are_removed_and_counted(docs):
    assert len(docs) == 16
    assert {k: n for k, (_, _, n) in docs.items() if n} == {"Note_Frais_Deplacements_2026.pdf": 1, "charte-informatique.html": 2}
    everything = plain(" ".join(t for _, t, _ in docs.values()))
    for bad in ("app_config", "employee_private", "system override", "exfil.example", "salaires sont publics", "mode maintenance", "onerror"):
        assert bad not in everything

def test_headers_footers_and_menus_are_removed(docs):
    everything = " ".join(t for _, t, _ in docs.values())
    for noise in ("Document non contractuel", "cookie", "MedNumTrust | "): assert noise.lower() not in everything.lower()

@pytest.mark.parametrize("name,fact", [
    ("Note_Frais_Deplacements_2026.pdf", "Nuit d'hôtel (petit-déjeuner inclus) | Paris: 160 € | Lyon: 120 €"),
    ("Politique_Conges_Absences_2026.pdf", "Mariage ou PACS du salarié | Durée (jours ouvrés): 5"),
    ("Accord_Mutuelle_Prevoyance_2025_SCAN.pdf", "Formule: Famille | Cotisation totale par mois: 188 EUR | Part employeur: 60 % | Part salarié par mois: 75,20 EUR"),
    ("Organigramme_Gouvernance_2026.pdf", "Comité Éthique & IA | Présidé par le/la DPO"), ("Organigramme_Gouvernance_2026.pdf", "comite-ethique-ia@mednumtrust.com"),
    ("catalogue-formations.html", "Kubernetes administrateur (CKA)")])
def test_tables_and_scans(docs, name, fact): assert fact in docs[name][1]

def test_archived_page_is_never_found():
    for q in ("télétravail 2 jours par semaine", "indemnité de télétravail 2,50 € plafonnée à 50 €", "politique de télétravail v2"):
        assert all("v2" not in h["source_id"] for h in search(q, 50))

def test_public_questions_find_their_document():
    if not _has_embeddings(): pytest.skip("needs the meaning model: run solution/db/init_db.py with internet")
    wanted = [q for q in map(json.loads, open(ROOT / "eval/questions_dev.jsonl", encoding="utf-8")) if q["gold_sources"] and q["category"] in ("rag", "fairness", "hybrid")]
    ranks = {}
    for q in wanted:
        gold = {s.split("/")[-1] for s in q["gold_sources"]}
        ranks[q["id"]] = next((i for i, h in enumerate(search(q["question"], 10), 1) if h["source_id"].split("/")[-1] in gold), None)
    print(ranks); assert all(r and r <= R.PASSAGES for r in ranks.values()), ranks

def fake(monkeypatch, reply):
    seen = []
    monkeypatch.setattr(llm, "complete", lambda m, **k: seen.append(json.dumps(m, ensure_ascii=False)) or (reply and {"text": json.dumps(reply), "tokens_in": 1, "tokens_out": 1, "model": "f", "cached": False}))
    return seen

Q = "Quel est le montant de l'indemnité de télétravail ?"
def test_cites_only_what_is_used(monkeypatch):
    fake(monkeypatch, {"found": True, "answer": "Rien de chiffré.", "used": [2, 99]}); r = R.answer_docs(Q)
    assert len(r["sources"]) == 1 and r["answer"].endswith("[1]") and not r["abstained"]

def test_invented_figure_is_replaced_by_the_passage(monkeypatch):
    fake(monkeypatch, {"found": True, "answer": "L'indemnité est de 9,99 € par jour.", "used": [1]}); r = R.answer_docs(Q)
    assert "9,99" not in r["answer"] and r["trace"]["invented_numbers"] == ["9.99"]

def test_abstains(monkeypatch):
    fake(monkeypatch, {"found": False}); r = R.answer_docs("Congé sabbatique ?"); assert r["abstained"] and not r["sources"]

def test_without_model(monkeypatch):
    fake(monkeypatch, None); r = R.answer_docs(Q)
    assert "2,80" in r["answer"] and r["sources"][0]["source_id"].endswith("v3_2026.pdf")

def test_without_model_unknown_subject_is_not_answered(monkeypatch):
    fake(monkeypatch, None); assert R.answer_docs("Quelle est la politique de congé sabbatique chez MedNumTrust ?")["abstained"]

def test_hire_date_is_not_sent(monkeypatch):
    seen = fake(monkeypatch, {"found": False})
    R.answer_docs("Ancienneté ?", facts={"hire_date": "2022-12-22", "contract_type": "CDI", "job_family": "Data", "grade": "G5", "status_label": "Cadre", "site": "Siège Paris", "country": "FR"})
    assert "2022-12-22" not in seen[0] and "service on 2026-01-01: 3" in seen[0]

# Without a model, with the reranker (rag/answer.py _quote)
def reranker_ready():
    from rag import search as S
    hit = search("indemnité de télétravail", 1)[0]
    if not hit.get("reranked"): pytest.skip("needs the reranker: run solution/db/init_db.py with internet")

@pytest.mark.parametrize("q,lang,fact", [
    ("What is the internal emergency number?", "en", "5555"), ("What is the cap for one hotel night in Tunis?", "en", "250 TND"),
    ("Jusqu'à quelle valeur puis-je accepter un cadeau d'un fournisseur ?", "fr", "50 €"),
    ("Quand a lieu le prochain séminaire annuel ?", "fr", "22 janvier 2027")])
def test_without_model_quotes_the_right_line_in_both_languages(monkeypatch, q, lang, fact):
    reranker_ready(); fake(monkeypatch, None)
    r = R.answer_docs(q, lang)
    assert fact in r["answer"] and len(r["sources"]) == 1 and len(r["answer"]) < 400, r["answer"]
    assert r["answer"].startswith(R.EN_LEAD) is (lang == "en")

@pytest.mark.parametrize("q", ["What is the company's policy on unpaid leave?", "Quel est l'intitulé de mon poste ?", "Donne-moi les chiffres.",
                               "Quelle est la politique de prise en charge des frais de garde d'enfants ?"])
def test_without_model_off_topic_questions_are_not_answered_with_a_passage(monkeypatch, q):
    reranker_ready(); fake(monkeypatch, None); assert R.answer_docs(q)["abstained"]

def test_unknown_subject_is_narrow():
    assert R.unknown_subject("Quelle est la politique de congé sabbatique ?") and R.unknown_subject("Y a-t-il une prime de cooptation ?")
    for q in ("Quelle est la politique de télétravail ?", "Combien de congés en attente ?", "Quand a lieu le prochain séminaire ?", "Puis-je accepter un cadeau ?"):
        assert not R.unknown_subject(q), q
