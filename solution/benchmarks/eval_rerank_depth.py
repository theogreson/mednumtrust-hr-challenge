"""How many passages to rerank: quality and time at depth 0, 2, 4 and 8. No LLM call.

eval_rerank_depth.py [--depths 0,2,4,8] [--repeat 2]
Same questions as eval_search.py (public and new, apart). Time = reranker only, per question, median and p95, after warm-up.
Also runs warm_up() as the API does at start, and reports the time it measured and the depth it chose.
Writes results/rerank_depth.json.
"""
import argparse, json, statistics, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from rag import search as S
from benchmarks.eval_search import questions, scores, name

def p95(xs): return sorted(xs)[max(0, round(0.95 * len(xs)) - 1)]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--depths", default="0,2,4,8"); ap.add_argument("--repeat", type=int, default=2)
    a = ap.parse_args()
    qs = questions()
    t = time.perf_counter(); S.warm_up(); start = {"warm_up_s": round(time.perf_counter() - t, 1), "depth_chosen": S._depth}
    merged = {q["id"]: S.search(q["question"], 10, reranker="none") for q in qs}       # merged order, computed once
    out = {"startup": start, "depths": {}}
    for d in map(int, a.depths.split(",")):
        S._depth = d
        ranks, times = {"public": [], "new": []}, []
        for q in qs:
            best = None
            for _ in range(a.repeat):
                t = time.perf_counter(); hits = S.rerank(q["question"], merged[q["id"]]); took = time.perf_counter() - t
                best = took if best is None else min(best, took)
            times.append(best)
            docs = list(dict.fromkeys(name(h["source_id"]) for h in hits))
            ranks[q["set"]].append(next((i + 1 for i, s in enumerate(docs) if s in q["gold"]), 0))
        out["depths"][d] = {"time_ms_median": round(statistics.median(times) * 1000), "time_ms_p95": round(p95(times) * 1000),
                            **{k: scores(v) for k, v in ranks.items()}}
        r = out["depths"][d]
        print(f"depth {d}: median {r['time_ms_median']} ms, p95 {r['time_ms_p95']} ms | public R@1 {r['public']['recall@1']} MRR {r['public']['mrr']} "
              f"| new R@1 {r['new']['recall@1']} MRR {r['new']['mrr']}")
    S._depth = start["depth_chosen"]
    print("startup:", start)
    (ROOT / "results/rerank_depth.json").write_text(json.dumps(out, indent=1), encoding="utf-8")

if __name__ == "__main__": main()
