"""Document tables as SQL (N14) and their measured accuracy (N17)."""
import sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "solution"), str(ROOT / "solution/benchmarks")]
from ingestion.tables import extract

def test_rows_of_a_section_make_one_table():
    sections = [{"locator": "p.1 §1", "title": "1. Plafonds", "text": "Intro.\nPoste: Repas | Paris: 25 € | Lyon: 22 €\nPoste: Taxi | Paris: Sur justificatif\nFin."},
                {"locator": "p.2", "title": "Chart", "text": "Finance | Aïcha Bertrand\nJuridique | Claire Fournier"},
                {"locator": "p.3", "title": "Prose", "text": "Pas de tableau ici, seulement une phrase avec | un trait."}]
    tables = extract("Finance/x.pdf", sections)
    assert [t["locator"] for t in tables] == ["p.1 §1", "p.2"]
    assert tables[0]["columns"] == ["Poste", "Paris", "Lyon"] and tables[0]["rows"][1] == {"Poste": "Taxi", "Paris": "Sur justificatif"}
    assert tables[1]["rows"][0] == {"c1": "Finance", "c2": "Aïcha Bertrand"}

def test_table_questions_are_answered_by_sql():
    import eval_ingestion as E
    r = E.table_questions()
    assert r["success"] == 1.0, [i for i in r["items"] if not i["ok"]]

def test_document_pay_grid_matches_the_hris():
    import eval_ingestion as E
    assert E.grid_consistency()["different"] == []

def test_archived_documents_have_no_rows_in_the_views():
    from rag.search import pool
    with pool().connection() as con:
        assert not con.execute("SELECT 1 FROM app.doc_rows WHERE source_id LIKE '%v2%'").fetchall()
        assert con.execute("SELECT amount FROM app.policy_expense_caps WHERE item LIKE 'Taxi%' AND place = 'Paris'").fetchone() == (None,)

@pytest.fixture(scope="module")
def tables_by_source():
    from ingestion.parse import documents
    return {m["source_id"]: extract(m["source_id"], s) for m, s, _ in documents()}

def test_text_and_scan_tables_match_the_hand_checked_cells(tables_by_source):
    import eval_ingestion as E
    r = E.table_metrics(tables_by_source)["tables"]
    for name in ("Note_Frais_Deplacements_2026.pdf", "Politique_Conges_Absences_2026.pdf", "Accord_Mutuelle_Prevoyance_2025_SCAN.pdf"):
        assert r[name]["cell_accuracy"] == 1.0, (name, r[name])
    assert r["Organigramme_Gouvernance_2026.pdf"]["cell_accuracy"] == 1.0           # read by the vision model (E9); Tesseract: 32 of 36 cells

def test_every_table_is_found_and_none_is_invented(tables_by_source):
    import eval_ingestion as E, json
    manifest = json.loads((ROOT / "data/sharepoint/sharepoint_manifest.json").read_text(encoding="utf-8"))
    c = E.coverage(tables_by_source, manifest)
    assert c["found"] == c["present"] == 10 and c["extra"] == 0, c
