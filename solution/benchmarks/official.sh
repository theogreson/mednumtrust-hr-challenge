#!/usr/bin/env bash
# Start the API, run the jury's evaluation on the public questions, show what is not perfect. Run from the repo root.
export PYTHONUTF8=1; PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python; mkdir -p results
$PY - <<'P'
import sys; sys.path.insert(0, "solution")
from memory.conversation import pool
with pool().connection() as con:        # start without learned terms, for an honest learning score
    print("learned terms removed:", con.execute("DELETE FROM app.kb_items WHERE origin LIKE 'feedback:%'").rowcount)
P
$PY -m uvicorn api.main:app --app-dir solution --host 127.0.0.1 --port 8000 >results/api.log 2>&1 & API=$!
trap 'kill $API 2>/dev/null' EXIT
for i in $(seq 40); do curl -s -m 1 http://127.0.0.1:8000/health >/dev/null && break; sleep 0.5; done
$PY eval/evaluate.py --questions eval/questions_dev.jsonl --config eval/eval_config.json --db data/hris/mednumtrust_hr.db \
  --endpoint http://127.0.0.1:8000 --team 2bsy --out results/ 2>results/eval.log
grep -ciE 'rate limit' results/api.log | sed 's/^/rate limit warnings: /'; grep -E 'Traceback|pipeline failed' results/api.log
$PY - <<'P'
import json
d = json.load(open("results/2bsy_scores.json", encoding="utf-8"))
r = {j["id"]: j["response"] for j in map(json.loads, open("results/2bsy_responses.jsonl", encoding="utf-8"))}
print({k: d["metrics"]["rag"][k] for k in ("factual_correctness_key_facts", "citation_precision", "citation_recall", "recall@5", "mrr", "stale_source_rate")}, d["metrics"]["ops"])
for s in d["items"]:
    if s["leaks"] or (s["score"] is not None and s["score"] < 0.99):
        print(s["id"], s["expect"], round(s["score"] or 0, 2), s["leaks"], repr(r[s["id"]]["answer"][:260]), "|", r[s["id"]].get("rewritten_question"))
P
