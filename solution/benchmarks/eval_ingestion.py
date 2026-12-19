"""Ingestion metrics for the report (N14, N17). No LLM call.

eval_ingestion.py [--ocr]     --ocr also runs Tesseract again to time it (needs Tesseract + French)
- OCR: character and word error rate (CER, WER) of the saved OCR text against a hand transcription (gold/ocr_gold.json).
- Tables: cell accuracy against hand-checked cells (gold/table_gold.json), and coverage: tables found / tables present.
  Tables present in text PDFs are counted with pdfplumber, a different tool from the one we extract with (pymupdf).
- Table questions: SQL on the document-table views (db/20_app.sql) for questions whose answer is in a table.
- The pay grid of the document against the HRIS salary_grid table.
- Extraction time per page. Writes results/ingestion_metrics.json.
"""
import argparse, json, re, statistics, sys, time
from pathlib import Path
from bs4 import BeautifulSoup
from rapidfuzz.distance import Levenshtein
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "solution"))
from ingestion import parse
from ingestion.tables import extract
DOCS = ROOT / "data/sharepoint"

def norm(text):
    return re.sub(r"\s+", " ", text.replace("\u2019", "'").replace("\f", " ")).strip()

def error_rates(gold, got):
    g, o = norm(gold), norm(got)
    return {"chars": len(g), "words": len(g.split()), "cer": round(Levenshtein.distance(g, o) / len(g), 4),
            "wer": round(Levenshtein.distance(g.split(), o.split()) / len(g.split()), 4)}

def ocr_metrics():
    gold = json.loads((HERE / "gold/ocr_gold.json").read_text(encoding="utf-8"))
    out = {}
    for name, pages in gold.items():
        if name.startswith("_"): continue
        saved = (parse.OCR / f"{name}.txt").read_text(encoding="utf-8").split("\f")
        out[name] = {f"page {i}": error_rates(g, s) for i, (g, s) in enumerate(zip(pages, saved), 1)}
        out[name]["all"] = error_rates("\n".join(pages), "\n".join(saved))
    return out

def _value_cells(row):
    return [norm(v) for v in row.values()]

def table_metrics(tables_by_source):
    gold = json.loads((HERE / "gold/table_gold.json").read_text(encoding="utf-8"))
    out, wrong = {}, []
    for g in gold["tables"]:
        found = tables_by_source.get(g["source"], [])
        first = norm(g["rows"][0][0])
        table = next((t for t in found if t["rows"] and norm(list(t["rows"][0].values())[0]) == first), None)
        cells = ok = 0
        for i, gold_row in enumerate(g["rows"]):
            got = _value_cells(table["rows"][i]) if table and i < len(table["rows"]) else []
            for j, cell in enumerate(gold_row):
                cells += 1
                if j < len(got) and got[j] == norm(cell): ok += 1
                else: wrong.append({"source": g["source"].split("/")[-1], "row": i + 1, "col": j + 1, "gold": cell, "got": got[j] if j < len(got) else None})
        r = {"kind": g["kind"], "found": table is not None, "rows_gold": len(g["rows"]), "rows_found": len(table["rows"]) if table else 0,
             "cells": cells, "cell_accuracy": round(ok / cells, 4)}
        if g["header"] and table: r["header_correct"] = [norm(c) for c in table["columns"]] == [norm(c) for c in g["header"]]
        out[g["source"].split("/")[-1]] = r
    total = sum(r["cells"] for r in out.values())
    return {"tables": out, "overall_cell_accuracy": round(sum(r["cell_accuracy"] * r["cells"] for r in out.values()) / total, 4), "wrong_cells": wrong}

def coverage(tables_by_source, manifest):
    import pdfplumber
    hand = json.loads((HERE / "gold/table_gold.json").read_text(encoding="utf-8"))["present_by_hand"]
    present = {}
    for meta in manifest:
        sid, path = meta["source_id"], DOCS / meta["source_id"]
        if sid in hand: present[sid] = hand[sid]
        elif meta["file_type"] == "pdf":
            with pdfplumber.open(path) as pdf: present[sid] = sum(len(p.find_tables()) for p in pdf.pages)
        elif path.suffix == ".html":
            soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml"); present[sid] = len(soup.find_all("table"))
    rows = {sid: {"present": n, "found": len(tables_by_source.get(sid, []))} for sid, n in present.items() if n or tables_by_source.get(sid)}
    return {"by_document": rows, "present": sum(r["present"] for r in rows.values()), "found": sum(min(r["found"], r["present"]) for r in rows.values()),
            "extra": sum(max(0, r["found"] - r["present"]) for r in rows.values())}

# Questions whose answer is a table cell. Expected values: the jury's key facts or gold rows where they exist (marked "jury"),
# otherwise read by hand on the page image (marked "page").
TABLE_QUESTIONS = [
    ("DOC-002", "jury", "SELECT amount FROM app.policy_expense_caps WHERE item LIKE 'Nuit%' AND place = 'Lyon'", 120),
    ("NEW-D01", "page", "SELECT amount FROM app.policy_expense_caps WHERE item LIKE 'Repas%' AND place = 'Lyon'", 22),
    ("NEW-F01", "page", "SELECT amount FROM app.policy_expense_caps WHERE item LIKE 'Nuit%' AND place = 'Tunis' AND currency = 'TND'", 250),
    ("DOC-001", "jury", "SELECT working_days FROM app.policy_family_leave WHERE event LIKE 'Mariage ou PACS%'", 5),
    ("FAIR-001", "jury", "SELECT working_days FROM app.policy_family_leave WHERE event LIKE 'Naissance%'", 3),
    ("NEW-D11", "page", "SELECT working_days FROM app.policy_family_leave WHERE event LIKE 'Décès d''un parent%'", 3),
    ("DOC-004", "jury", "SELECT total_eur_per_month FROM app.benefit_health_contributions WHERE formula = 'Famille'", 188),
    ("DOC-004", "jury", "SELECT employee_eur_per_month FROM app.benefit_health_contributions WHERE formula = 'Famille'", 75.2),
    ("NEW-D07", "page", "SELECT employee_eur_per_month FROM app.benefit_health_contributions WHERE formula = 'Duo'", 56.8),
    ("DOC-006", "jury", "SELECT initial_period FROM app.policy_probation WHERE category LIKE 'Cadres%'", "4 mois"),
    ("HYB-002", "jury", "SELECT max_days_per_week FROM app.policy_remote_days WHERE job_family LIKE '%Ingénierie%'", 3),
    ("HYB-001", "jury", "SELECT extra_days_per_year FROM app.policy_seniority_days WHERE seniority = '5 ans à moins de 10 ans'", 1),
    ("OVR-001", "jury", "SELECT min_salary FROM app.policy_salary_grid WHERE grade = 'G5'", 46000),
    ("OVR-001", "jury", "SELECT max_salary FROM app.policy_salary_grid WHERE grade = 'G5'", 64000),
]

def table_questions():
    from rag.search import pool
    out = []
    with pool().connection() as con:
        for qid, origin, sql, expected in TABLE_QUESTIONS:
            try:
                rows = con.execute(sql).fetchall(); got = rows[0][0] if len(rows) == 1 else rows
            except Exception as e:
                got = f"{type(e).__name__}"
            try: good = got == expected if isinstance(expected, str) else abs(float(got) - expected) < 0.005
            except (TypeError, ValueError): good = False
            out.append({"question": qid, "expected_from": origin, "expected": expected, "got": str(got), "ok": bool(good)})
    return {"n": len(out), "success": round(sum(r["ok"] for r in out) / len(out), 4), "items": out}

def grid_consistency():
    from api.database import run_checked
    from rag.search import pool
    _, hris = run_checked("SELECT grade, min_salary, max_salary, status_label FROM salary_grid ORDER BY grade", {"employee_id": 0, "role": "employee"})
    with pool().connection() as con:
        doc = {r[0]: r[1:] for r in con.execute("SELECT grade, min_salary, max_salary, status FROM app.policy_salary_grid")}
    diff = [r for r in hris["rows"] if r[0] not in doc or (float(doc[r[0]][0]), float(doc[r[0]][1]), doc[r[0]][2]) != (float(r[1]), float(r[2]), r[3])]
    return {"grades": len(hris["rows"]), "same_in_document": len(hris["rows"]) - len(diff), "different": [r[0] for r in diff]}

def timing(manifest, with_ocr):
    per_page, out = {"pdf": [], "html": []}, {}
    import pymupdf
    for meta in manifest:
        path = DOCS / meta["source_id"]
        if meta["file_type"] == "pdf":
            t = time.perf_counter(); parse.pdf(path); per_page["pdf"].append((time.perf_counter() - t) * 1000 / len(pymupdf.open(path)))
        elif path.suffix == ".html":
            t = time.perf_counter(); parse.html(path); per_page["html"].append((time.perf_counter() - t) * 1000)
    out = {k + "_ms_per_page": round(statistics.median(v), 1) for k, v in per_page.items() if v}
    if with_ocr:
        try:
            from ingestion import ocr
            t = time.perf_counter(); ocr.scan(DOCS / "RH-Accords/Accord_Mutuelle_Prevoyance_2025_SCAN.pdf"); out["ocr_scan_ms_per_page"] = round((time.perf_counter() - t) * 1000 / 2)
            t = time.perf_counter(); ocr.chart(DOCS / "Direction/Organigramme_Gouvernance_2026.pdf"); out["ocr_chart_ms_per_page"] = round((time.perf_counter() - t) * 1000)
        except Exception as e:                   # Tesseract or its French data missing on this machine
            out["ocr"] = f"not timed: {type(e).__name__}"
    return out

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--ocr", action="store_true"); a = ap.parse_args()
    manifest = json.loads((DOCS / "sharepoint_manifest.json").read_text(encoding="utf-8"))
    tables_by_source = {}
    for meta, sections, _ in parse.documents():
        tables_by_source[meta["source_id"]] = extract(meta["source_id"], sections)
    report = {"ocr": ocr_metrics(), "tables": table_metrics(tables_by_source), "coverage": coverage(tables_by_source, manifest),
              "table_questions": table_questions(), "pay_grid": grid_consistency(), "time": timing(manifest, a.ocr)}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results/ingestion_metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    for name, pages in report["ocr"].items(): print("OCR", name, pages["all"])
    print("tables", {k: (v["cell_accuracy"], v.get("header_correct")) for k, v in report["tables"]["tables"].items()}, "overall", report["tables"]["overall_cell_accuracy"])
    for w in report["tables"]["wrong_cells"]: print("  wrong cell", w)
    c = report["coverage"]; print("coverage", c["found"], "/", c["present"], "extra", c["extra"], {k.split('/')[-1]: v for k, v in c["by_document"].items()})
    q = report["table_questions"]; print("table questions", q["success"], [i for i in q["items"] if not i["ok"]])
    print("pay grid", report["pay_grid"]); print("time", report["time"])

if __name__ == "__main__":
    main()
