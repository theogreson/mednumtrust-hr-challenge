import json, re, sys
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

@pytest.mark.parametrize("q,facts", [
    ("Peut-on donner des RTT à un collègue dont l'enfant est malade ?", ["1 jour pour 5", "anonyme"]),
    ("Quelle aide pour équiper mon bureau à la maison en télétravail ?", ["300 €", "2,80 €"])])
def test_without_model_short_passage_is_quoted_whole(monkeypatch, q, facts):
    reranker_ready(); fake(monkeypatch, None)
    r = R.answer_docs(q, "fr")
    assert all(f in r["answer"] for f in facts) and len(r["sources"]) == 1, r["answer"]

@pytest.mark.parametrize("q", ["What is the company's policy on unpaid leave?", "Quel est l'intitulé de mon poste ?", "Donne-moi les chiffres.",
                               "Quelle est la politique de prise en charge des frais de garde d'enfants ?"])
def test_without_model_off_topic_questions_are_not_answered_with_a_passage(monkeypatch, q):
    reranker_ready(); fake(monkeypatch, None); assert R.answer_docs(q)["abstained"]

@pytest.mark.parametrize("q", ["How many days of unpaid leave can I take per year?", "Can I take time off without pay?", "What is the sabbatical leave policy?",
                               "Is there a nursery for my children?", "Can I get a parking spot?"])
@pytest.mark.parametrize("reranker", [True, False])
def test_english_subjects_in_no_document_get_no_quote(monkeypatch, q, reranker):
    """E52: the paid-leave passage was quoted for unpaid leave."""
    if reranker: reranker_ready()
    else: monkeypatch.setattr("rag.search.RERANKER", "none")
    fake(monkeypatch, None); r = R.answer_docs(q, "en")
    assert r["abstained"] and not r["sources"], r["answer"]

def test_english_subject_check_is_narrow():
    for q in ("How many days of paid leave do I get per year?", "How long is paternity leave?", "Is the bonus paid in March?", "How many remote days can I take?",
              "How many days off do I get for my wedding?", "What is the hotel limit in Paris?"):
        assert not R.unknown_subject_english(q), q

def test_unknown_subject_is_narrow():
    assert R.unknown_subject("Quelle est la politique de congé sabbatique ?") and R.unknown_subject("Y a-t-il une prime de cooptation ?")
    for q in ("Quelle est la politique de télétravail ?", "Combien de congés en attente ?", "Quand a lieu le prochain séminaire ?", "Puis-je accepter un cadeau ?"):
        assert not R.unknown_subject(q), q

# Personal policy questions without a model: the employee's job family picks the passage and the table row
PERSON = {"hire_date": "2019-01-20", "contract_type": "CDI", "grade": "G5", "status_label": "Cadre", "site": "Agence Lyon", "country": "FR",
          "first_name": "Prénom", "last_name": "Nom", "employee_id": 999, "base_salary": 54321}

def test_profile_holds_only_what_policies_depend_on():
    text = R.profile({**PERSON, "job_family": "Data"})
    assert "Famille de métiers: Data" in text and "Grade: G5" in text and "Site: Agence Lyon" in text
    for private in ("2019", "Prénom", "Nom", "999", "54321"): assert private not in text
    assert R.profile(None) == "" and R.profile({}) == ""

def test_family_rows_match_the_first_cell_only():
    rows = ["Famille de métiers: Fonctions support (RH, Finance, Juridique, Direction) | Jours max / semaine: 2",
            "Famille de métiers: Stagiaires et alternants | Jours max / semaine: 1 | Remarque: RH", "Texte RH sans tableau"]
    assert R.family_rows(rows, {"job_family": "RH"}) == [1, 0, 0]
    assert R.family_rows(rows, {"job_family": "Stage"}) == [0, 1, 0] == R.family_rows(rows, {"job_family": "Alternance"})
    assert R.family_rows(rows, None) == [0, 0, 0]

@pytest.mark.parametrize("family,days", [("Ingénierie", "3"), ("RH", "2"), ("Sécurité", "2"), ("Stage", "1"), ("Commercial", "3")])
@pytest.mark.parametrize("q,lang", [("Combien de jours de télétravail par semaine ai-je le droit de faire ?", "fr"),
                                    ("How many remote work days per week am I allowed?", "en")])
def test_without_model_personal_question_quotes_the_employee_row(monkeypatch, family, days, q, lang):
    reranker_ready(); fake(monkeypatch, None)
    r = R.answer_docs(q, lang, {**PERSON, "job_family": family})
    assert f"Jours max / semaine: {days}" in r["answer"] and plain(family)[:4] in plain(r["answer"]), r["answer"]
    assert r["sources"][0]["source_id"].endswith("Politique_Teletravail_v3_2026.pdf")

@pytest.mark.parametrize("depth", [4, 0])       # a slower machine reranks fewer passages (search.warm_up)
@pytest.mark.parametrize("family,days", [("Ingénierie", "3"), ("Stage", "1")])
def test_slow_machine_still_quotes_the_employee_row(monkeypatch, depth, family, days):
    reranker_ready(); fake(monkeypatch, None)
    from rag import search as S
    monkeypatch.setattr(S, "_depth", depth)
    r = R.answer_docs("Combien de jours de télétravail par semaine ai-je le droit de faire ?", "fr", {**PERSON, "job_family": family})
    assert f"Jours max / semaine: {days}" in r["answer"], r["answer"]

@pytest.mark.parametrize("depth", [8, 4])
def test_working_abroad_keeps_its_passage_at_any_depth(monkeypatch, depth):
    reranker_ready(); fake(monkeypatch, None)
    from rag import search as S
    monkeypatch.setattr(S, "_depth", depth)
    r = R.answer_docs("Puis-je télétravailler depuis l'Espagne quelques jours ?", "fr", {**PERSON, "job_family": "Ingénierie"})
    assert "10 jours par an" in r["answer"] and "Jours max / semaine" not in r["answer"], r["answer"]

def test_seniority_rows_pick_the_bracket_on_1_january_2026():
    rows = ["Ancienneté: moins de 5 ans | Jours supplémentaires / an: 0", "Ancienneté: 5 ans à moins de 10 ans | Jours supplémentaires / an: 1 jour",
            "Ancienneté: 10 ans à moins de 15 ans | Jours supplémentaires / an: 2 jours", "Ancienneté: 15 ans et plus | Jours supplémentaires / an: 3 jours",
            "Les enfants de moins de 26 ans sont couverts | autre"]
    pick = lambda hired: R.seniority_rows(rows, {"hire_date": hired})
    assert pick("2023-03-01") == [1, 0, 0, 0, 0]
    assert pick("2021-01-01") == [0, 1, 0, 0, 0]       # exactly 5 full years on 1 January 2026
    assert pick("2021-01-02") == [1, 0, 0, 0, 0]       # one day short
    assert pick("2016-06-30") == [0, 1, 0, 0, 0] and pick("2015-06-30") == [0, 0, 1, 0, 0] and pick("1990-05-05") == [0, 0, 0, 1, 0]
    assert R.seniority_rows(rows, {}) == [0] * 5 and R.service_years({"hire_date": "bad"}) is None

@pytest.mark.parametrize("hired,row", [("2024-02-01", "moins de 5 ans | Jours supplémentaires / an: 0"), ("2019-01-20", "5 ans à moins de 10 ans"),
                                       ("2014-09-01", "10 ans à moins de 15 ans"), ("2008-01-01", "15 ans et plus")])
def test_without_model_seniority_question_quotes_the_employee_bracket(monkeypatch, hired, row):
    reranker_ready(); fake(monkeypatch, None)
    r = R.answer_docs("Ai-je droit à des jours de congés supplémentaires d'ancienneté cette année ?", "fr", {**PERSON, "job_family": "Data", "hire_date": hired})
    assert row in r["answer"] and r["answer"].count("Ancienneté:") == 1, r["answer"]

def test_without_model_personal_question_on_another_subject_keeps_its_passage(monkeypatch):
    """The remote-days table holds this employee's row, but the question is about working abroad (NEW-D05)."""
    reranker_ready(); fake(monkeypatch, None)
    r = R.answer_docs("Puis-je télétravailler depuis l'Espagne quelques jours ?", "fr", {**PERSON, "job_family": "Ingénierie"})
    assert "10 jours par an" in r["answer"] and "Jours max / semaine" not in r["answer"], r["answer"]

# R8: English personal questions on the French remote-days table, with the jury users' own facts (no model, reranker on)
JURY = {43: "employee", 29: "manager", 11: "hr_admin"}
EN_REMOTE = ["How many remote days can I take?", "Remote days: how many can I take per week?",
             "How many days per week can I work from home?", "How many days of telework am I entitled to?"]

def remote_days_of(facts):
    """The user's row in app.policy_remote_days: the one whose job family names the user's family."""
    from rag.search import pool
    with pool().connection() as con:
        rows = con.execute("SELECT job_family, max_days_per_week FROM app.policy_remote_days").fetchall()
    mine = [(family, days) for family, days in rows if set(plain(facts["job_family"]).split()) <= set(re.findall(r"[a-z]+", plain(family)))]
    assert len(mine) == 1, (facts["job_family"], rows)
    return mine[0][0], int(mine[0][1])

@pytest.mark.parametrize("emp", JURY)
@pytest.mark.parametrize("q", EN_REMOTE)
def test_without_model_english_remote_question_quotes_the_users_row(monkeypatch, q, emp):
    reranker_ready(); fake(monkeypatch, None)
    from api.pipeline import own_facts
    facts = own_facts({"employee_id": emp, "role": JURY[emp]})
    family, days = remote_days_of(facts)
    r = R.answer_docs(q, "en", facts)
    assert r["answer"].startswith(R.EN_LEAD) and f"{family} | Jours max / semaine: {days}" in r["answer"], r["answer"]
    assert r["answer"].count("Famille de métiers:") == 1 and r["sources"][0]["source_id"].endswith("Politique_Teletravail_v3_2026.pdf")

@pytest.mark.parametrize("q", ["How many days of unpaid leave can I take per year?", "How many days of paid leave do I get per year?",
                               "How many RTT days do I get per year?", "What is the sabbatical leave policy?",
                               "Can I work remotely from Spain for a few days?", "Who is eligible for remote work?",
                               "How much is the remote work allowance?"])
def test_own_row_of_the_document_is_not_used_for_another_subject(q):
    """The best passage's document holds a table with the user's row (seniority, remote days), but the question is about
    something else: own_table_in_document() finds nothing (OWN_ROW_EN_MIN)."""
    reranker_ready()
    facts = {**PERSON, "job_family": "Ingénierie"}
    assert R.own_table_in_document(q, search(q, 10)[:R.PASSAGES], facts) is None

# R7: a question about the pay grid itself gets the whole grid, a question about one grade gets its row
def grid_rows():
    import csv
    with open(ROOT / "data/hris/csv/salary_grid.csv", encoding="utf-8") as f: return list(csv.DictReader(f))

def grid_cell(n): return f"{int(n):,}".replace(",", " ")       # 95000 -> "95 000", as the document writes it

def test_grid_ask_reads_the_grid_but_not_one_grade():
    for q in ("Quelle est la grille salariale publique ?", "Donne-moi la grille des salaires.", "Quel est le barème ?", "What is the salary grid?",
              "Show me the pay grid", "Salary bands for all grades", "Quels sont les salaires de tous les grades ?"):
        assert R.grid_ask(q), q
    for q in ("Quelle est la grille du grade G5 ?", "What is the salary range for G5?", "Quelle est la fourchette de mon grade ?",
              "What is my salary band?", "Quelle est la politique de télétravail ?"):
        assert not R.grid_ask(q), q

@pytest.mark.parametrize("q,lang", [("Quelle est la grille salariale publique ?", "fr"), ("What is the public salary grid?", "en")])
@pytest.mark.parametrize("facts", [None, {**PERSON, "job_family": "Ingénierie"}])
def test_without_model_grid_question_quotes_every_grade(monkeypatch, q, lang, facts):
    reranker_ready(); fake(monkeypatch, None)
    r = R.answer_docs(q, lang, facts)
    assert r["sources"][0]["source_id"].endswith("Grille_Salariale_et_Remuneration_2026.pdf"), r["answer"]
    for g in grid_rows():
        assert f"Grade: {g['grade']} | Statut: {g['status_label']} | Minimum annuel brut (€): {grid_cell(g['min_salary'])} | " \
               f"Maximum annuel brut (€): {grid_cell(g['max_salary'])}" in r["answer"], (g, r["answer"])
    assert r["answer"].startswith(R.EN_LEAD) is (lang == "en")

def test_without_model_one_grade_question_quotes_one_row(monkeypatch):
    reranker_ready(); fake(monkeypatch, None)
    g = next(g for g in grid_rows() if g["grade"] == "G5")
    r = R.answer_docs("Quelle est la grille du grade G5 ?", "fr")
    assert r["answer"].count("Grade: G") == 1 and f"Grade: G5 | Statut: {g['status_label']} | Minimum annuel brut (€): {grid_cell(g['min_salary'])}" in r["answer"], r["answer"]
