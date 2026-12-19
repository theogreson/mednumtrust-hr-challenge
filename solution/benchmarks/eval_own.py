"""Run our own questions through the whole pipeline, for a person to check. eval_own.py [ID ...] [--file own_questions.jsonl] [--pace 8]"""
import argparse, json, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from api.pipeline import respond
ap = argparse.ArgumentParser(); ap.add_argument("ids", nargs="*"); ap.add_argument("--file", default="own_questions.jsonl"); ap.add_argument("--pace", type=float, default=8)
a = ap.parse_args()
for q in map(json.loads, open(HERE / a.file, encoding="utf-8")):
    if a.ids and q["id"] not in a.ids: continue
    t = time.perf_counter()
    r = respond(q["question"], {"employee_id": q["employee_id"], "role": q["role"]})
    dt = time.perf_counter() - t
    got = "refuse" if r.get("refused") else "clarify" if r.get("needs_clarification") else "answer"
    print(f"{q['id']} expected={q['expect']} got={got} route={r['route']} {dt:.1f}s\n  Q {q['question']}\n  A {r['answer']}\n  SQL {r.get('sql')}\n"
          f"  sources {[(s['source_id'].split('/')[-1], s['locator']) for s in r.get('sources', [])]} errors {(r['trace'].get('sql') or {}).get('errors')}", flush=True)
    if dt > 0.4: time.sleep(max(0, a.pace - dt))
