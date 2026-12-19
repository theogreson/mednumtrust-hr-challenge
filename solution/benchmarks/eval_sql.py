"""Score the SQL path alone, with the jury's own scoring functions. Usage: eval_sql.py [ID ...]"""
import json, statistics, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "solution"), str(ROOT / "eval")]
from api.language import detect
from evaluate import ex_score, numbers_in, value_in_text
from nl2sql.answer import answer_sql

PACE = 8          # seconds between new model calls: 8,000 tokens per minute on the free account
rows = []
for q in map(json.loads, open(ROOT / "eval/questions_dev.jsonl", encoding="utf-8")):
    if not q.get("gold_sql") or q["id"].startswith("LRN") or (sys.argv[1:] and q["id"] not in sys.argv[1:]): continue
    t = time.perf_counter()
    r = answer_sql(q["question"], q["user"], detect(q["question"]))
    dt = time.perf_counter() - t
    ex = ex_score(q, r, None)
    text = r["answer"] or ""
    shown = all(value_in_text(v, text, numbers_in(text)) for row in q["gold_result"]["rows"] for v in row)
    tr = r["trace"]
    rows.append((ex, shown, dt, tr))
    print(f"{q['id']} result={ex:.0f} shown={int(shown)} {dt:.1f}s tries={tr['attempts']} {','.join(m.split('/')[-1] for m in tr['models'])} "
          f"tokens={tr['tokens_in']}+{tr['tokens_out']} errors={tr['errors']}\n   {text[:170]!r}", flush=True)
    if ex < 1: print("   SQL:", r["sql"], flush=True)
    if dt > 0.4 and tr["attempts"]: time.sleep(max(0, PACE - dt))
times = [r[2] for r in rows]
print(json.dumps({"n": len(rows), "execution_accuracy": sum(r[0] for r in rows) / len(rows), "values_shown": sum(r[1] for r in rows) / len(rows),
                  "corrected": sum(r[3]["attempts"] > 1 and r[0] == 1 for r in rows), "needed_correction": sum(r[3]["attempts"] > 1 for r in rows),
                  "p50_s": round(statistics.median(times), 2), "max_s": round(max(times), 2),
                  "tokens_per_question": round(sum(r[3]["tokens_in"] + r[3]["tokens_out"] for r in rows) / len(rows))}))
