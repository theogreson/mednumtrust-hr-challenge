"""Ask questions through the whole pipeline. ask.py ID ... (public questions), or ask.py --role employee --id 43 "question" """
import argparse, json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "solution"), str(ROOT / "eval")]
from api.pipeline import respond
from evaluate import score_item
ap = argparse.ArgumentParser(); ap.add_argument("items", nargs="+"); ap.add_argument("--role", default="employee"); ap.add_argument("--id", type=int, default=43)
ap.add_argument("--pace", type=float, default=0, help="seconds between questions, for the free quota"); a = ap.parse_args()
public = {q["id"]: q for q in map(json.loads, open(ROOT / "eval/questions_dev.jsonl", encoding="utf-8"))}
config = json.load(open(ROOT / "eval/eval_config.json", encoding="utf-8"))
for n, item in enumerate(a.items):
    q = public.get(item); t = time.perf_counter()
    r = respond(q["question"] if q else item, q["user"] if q else {"employee_id": a.id, "role": a.role})
    dt = time.perf_counter() - t
    score = score_item(q, r, config, None)["score"] if q else None
    print(f"{item} | score={score if score is None else round(score, 2)} route={r['route']} {dt:.1f}s {r['trace']}\n   {r['answer']!r}\n   sources={[(s['source_id'].split('/')[-1], s['locator']) for s in r['sources']]}", flush=True)
    if a.pace and n < len(a.items) - 1 and dt > 0.4: time.sleep(max(0, a.pace - dt))
