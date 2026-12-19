"""SQL numbers for the report: same questions, same model, two ways of choosing the examples.

  LLM_MODEL=openai/gpt-oss-20b python solution/benchmarks/compare_sql.py datrics words
Uses the jury's own comparison (results_match). Pauses to stay under the free quota; pauses are not counted in the times.
Questions: the public SQL ones, our new ones, and sql_questions.jsonl (12 we wrote: not independent)."""
import json, os, sys, time
from collections import defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path[:0] = [str(ROOT / "solution"), str(ROOT / "eval")]
from evaluate import results_match
from api import llm
from api.database import run_checked
from nl2sql import rules
from nl2sql.answer import answer_sql
from nl2sql.train_kb import parse_sql
ADMIN = {"employee_id": 13, "role": "hr_admin"}

def questions():
    for f in ("eval/questions_dev.jsonl", "solution/benchmarks/new_questions.jsonl", "solution/benchmarks/sql_questions.jsonl"):
        for q in map(json.loads, open(ROOT / f, encoding="utf-8")):
            if q.get("gold_sql") and q.get("category") != "hybrid" and not q["id"].startswith("LRN"):
                user = q.get("user") or ADMIN
                yield q, user, q["gold_result"]["rows"] if q.get("gold_result") else run_checked(q["gold_sql"], ADMIN)[1]["rows"]

def main(methods):
    rows = defaultdict(list)
    rules.build = lambda *a, **k: None               # measure the model path alone
    for q, user, gold in questions():
        for m in methods:
            os.environ["SQL_RETRIEVAL"] = m; start = time.time()
            r = answer_sql(q["question"], user, q["lang"])
            while not r["trace"]["attempts"]:       # quota reached: wait, never score the no-model fallback
                wait = max([u - time.monotonic() for u in llm._blocked_until.values()] + [5]); print(f"  waiting {wait:.0f} s", flush=True)
                if wait > 900: sys.exit("daily quota reached; answers so far are cached, run again later")
                time.sleep(wait + 1); start = time.time(); r = answer_sql(q["question"], user, q["lang"])
            spent = time.time() - start; t = r["trace"]
            ok = results_match(gold, r["sql_result"]["rows"] if r["sql_result"] else None); need = set(parse_sql(q["gold_sql"])["tables"])
            rows[m].append({"id": q["id"], "ok": ok, "seconds": round(spent, 2), "valid_first": not t["errors"] and bool(r["sql"]), "table_recall": len(need & set(t.get("tables") or need)) / len(need),
                            "sql": r["sql"], **{k: t.get(k) for k in ("mode", "level", "attempts", "cached", "errors", "tokens_in", "tokens_out")}})
            print(f"{q['id']:8} {m:8} {'ok ' if ok else 'BAD'} {t['mode']} {t.get('level')} tries {t['attempts']} {spent:.1f}s" + ("" if ok else f" | {r['sql']} {t['errors']}"), flush=True)
            if t["attempts"] > t.get("cached", 0): time.sleep(max(0, (t["tokens_in"] + t["tokens_out"]) / 8000 * 60 - spent + 1))
    (ROOT / "results").mkdir(exist_ok=True); (ROOT / "results" / "sql_comparison.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for m, l in rows.items():
        n = len(l); model = [x for x in l if x["mode"] == "model"]; s = sorted(x["seconds"] for x in model if not x["cached"]) or [0]
        print(f"\n{m}: execution accuracy {sum(x['ok'] for x in l):.0f}/{n}, by the model {len(model)}/{n}, valid at first try {sum(x['valid_first'] for x in model)}/{len(model)}, corrected {sum(x['attempts'] > 1 for x in model)}, "
              f"p50 {s[len(s) // 2]}s, p95 {s[int(len(s) * .95)]}s, tokens/question {sum(x['tokens_in'] + x['tokens_out'] for x in l) / n:.0f}")
        levels = defaultdict(list)
        for x in l: levels[x["level"]].append(x["ok"])
        print("  per level:", {k: f"{sum(v):.0f}/{len(v)}" for k, v in levels.items()})

if __name__ == "__main__": main(sys.argv[1:] or ["datrics", "words"])
