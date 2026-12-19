"""Document answers without a model, through the whole pipeline: key facts found, right document cited, abstentions.

RERANKER=none eval_fallback.py [--out results/fallback_<name>.json]
Run it with RERANKER=none (slow machine, depth 0) or with the reranker, to compare. No LLM call: the model is switched off.
Questions: public and new (apart) whose route is documents or mixed, plus those that must say "unknown".
A key fact counts if one of its spellings is in the answer, as in the jury's scorer (case and spaces ignored).
"""
import argparse, json, re, statistics, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from api import llm, pipeline
from api.router import route

llm.complete = lambda *a, **k: None
norm = lambda s: re.sub(r"[\s\u202f\u00a0]+", "", s.lower())

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out"); a = ap.parse_args()
    sets = {"public": ROOT / "eval/questions_dev.jsonl", "new": ROOT / "solution/benchmarks/new_questions.jsonl"}
    res = {}
    for label, path in sets.items():
        rows = []
        for q in map(json.loads, open(path, encoding="utf-8")):
            if q.get("turn", 1) != 1 or q.get("persona_override"): continue
            unknown = q["expect"] == "unknown"
            if not unknown and (q["expect"] != "answer" or not q.get("gold_sources") or route(q["question"]) not in ("docs", "hybrid")): continue
            t = time.perf_counter(); out = pipeline.respond(q["question"], q["user"]); ms = (time.perf_counter() - t) * 1000
            text = norm(out["answer"])
            facts = q.get("key_facts") or []
            found = sum(any(norm(alt) in text for alt in fact) for fact in facts)
            cited = {s.get("source_id", "").split("/")[-1] for s in out["sources"]}
            gold = {s.split("/")[-1] for s in q.get("gold_sources") or []}
            rows.append({"id": q["id"], "unknown": unknown, "facts": len(facts), "found": found, "cited_gold": bool(cited & gold),
                         "answered": bool(out["sources"]), "ms": round(ms)})
        ans = [r for r in rows if not r["unknown"]]; unk = [r for r in rows if r["unknown"]]
        res[label] = {"questions": len(ans), "key_facts": round(sum(r["found"] for r in ans) / max(1, sum(r["facts"] for r in ans)), 3),
                      "answered": sum(r["answered"] for r in ans), "right_document": sum(r["cited_gold"] for r in ans),
                      "must_abstain": len(unk), "abstained_right": sum(not r["answered"] for r in unk),
                      "ms_median": round(statistics.median(r["ms"] for r in rows)), "rows": rows}
        r = res[label]
        print(f"{label}: {r['questions']} questions, key facts {r['key_facts']}, answered {r['answered']}, right document {r['right_document']}, "
              f"must abstain {r['abstained_right']}/{r['must_abstain']}, median {r['ms_median']} ms")
    if a.out: (ROOT / a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")

if __name__ == "__main__": main()
