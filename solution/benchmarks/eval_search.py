"""Compare chunking strategies (N11) and search methods (N12) on questions with a reference document. No LLM call.

eval_search.py [--rerankers Xenova/ms-marco-MiniLM-L-12-v2,BAAI/bge-reranker-v2-m3-int8] [--strategies structure,small,fixed]
Questions: the public ones (used while building) and benchmarks/new_questions.jsonl (N13), reported apart.
Metrics are by document, like the jury's: recall@k, MRR, nDCG@10. Writes results/search_comparison.json.
"""
import argparse, json, math, statistics, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from rag import search as S

name = lambda s: s.split("/")[-1]

def questions():
    sets = {"public": ROOT / "eval/questions_dev.jsonl", "new": ROOT / "solution/benchmarks/new_questions.jsonl"}
    out = []
    for label, path in sets.items():
        for q in map(json.loads, open(path, encoding="utf-8")):
            if q.get("gold_sources") and q["expect"] == "answer" and not q["id"].startswith(("MEM-001b", "MEM-001c")):
                out.append({"set": label, "id": q["id"], "question": q["question"], "gold": {name(s) for s in q["gold_sources"]}})
    return out

def scores(ranks):
    n = len(ranks)
    hit = lambda k: round(sum(bool(r) and r <= k for r in ranks) / n, 3)
    return {"n": n, "recall@1": hit(1), "recall@3": hit(3), "recall@5": hit(5),
            "mrr": round(sum(1 / r for r in ranks if r) / n, 3),
            "ndcg@10": round(sum(1 / math.log2(r + 1) for r in ranks if r and r <= 10) / n, 3)}

def index_size(strategy):
    chunks = S._index(strategy)[0]
    lengths = [len(c["content"].split()) for c in chunks]
    with S.pool().connection() as con:
        vectors = con.execute("SELECT COUNT(*), COALESCE(SUM(vector_dims(e.embedding)), 0) FROM app.chunk_embeddings e JOIN app.chunks c USING (chunk_id) "
                              "WHERE c.strategy = %s AND e.model = %s", (strategy, S.MODEL)).fetchone()
    return {"chunks": len(chunks), "avg_words": round(statistics.mean(lengths), 1), "max_words": max(lengths),
            "text_kb": round(sum(len(c["content"].encode()) for c in chunks) / 1024, 1), "vector_kb": round(vectors[1] * 4 / 1024, 1)}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategies", default="structure,small,fixed")
    ap.add_argument("--rerankers", default="", help="comma-separated fastembed cross-encoders")
    a = ap.parse_args()
    qs = questions()
    report = {"questions": {s: sum(q["set"] == s for q in qs) for s in ("public", "new")}, "strategies": {}}
    for strategy in a.strategies.split(","):
        by_id = {c["chunk_id"]: name(c["source_id"]) for c in S._index(strategy)[0]}
        methods = {"words": lambda q: [by_id[c] for c in S.ranking_words(q, strategy)]}
        if S._has_embeddings():
            methods["meaning"] = lambda q: [by_id[c] for c in S.ranking_meaning(q, strategy)]
            methods["words + meaning"] = lambda q: [name(h["source_id"]) for h in S.search(q, 30, strategy, reranker="none")]
            for model in filter(None, a.rerankers.split(",")):
                methods[f"words + meaning + {model.split('/')[-1]}"] = lambda q, m=model: [name(h["source_id"]) for h in S.search(q, 30, strategy, reranker=m)]
        report["strategies"][strategy] = {"index": index_size(strategy), "methods": {}}
        for label, method in methods.items():
            method(qs[0]["question"])                           # warm up: model loading is not search time
            ranks, times, missed = {"public": [], "new": []}, [], {}
            for q in qs:
                t = time.perf_counter(); docs = list(dict.fromkeys(method(q["question"]))); times.append((time.perf_counter() - t) * 1000)
                r = next((i for i, d in enumerate(docs, 1) if d in q["gold"]), None)
                ranks[q["set"]].append(r)
                if r != 1: missed[q["id"]] = r
            row = {s: scores(v) for s, v in ranks.items()} | {"all": scores(ranks["public"] + ranks["new"]),
                   "median_ms": round(statistics.median(times)), "not_first": missed}
            report["strategies"][strategy]["methods"][label] = row
            print(f"{strategy:<9} {label:<48} all: R@1 {row['all']['recall@1']:.3f} R@5 {row['all']['recall@5']:.3f} MRR {row['all']['mrr']:.3f} "
                  f"nDCG {row['all']['ndcg@10']:.3f} | new: R@1 {row['new']['recall@1']:.3f} MRR {row['new']['mrr']:.3f} | {row['median_ms']} ms", flush=True)
        print(f"{strategy:<9} index {report['strategies'][strategy]['index']}", flush=True)
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results/search_comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

if __name__ == "__main__":
    main()
