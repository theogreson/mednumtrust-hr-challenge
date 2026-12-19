"""Compare document search methods on the public questions that have a reference document. No model call."""
import json, math, statistics, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from rag import search as S
name = lambda s: s.split("/")[-1]
by_id = {c["chunk_id"]: name(c["source_id"]) for c in S._index()[0]}
questions = [q for q in map(json.loads, open(ROOT / "eval/questions_dev.jsonl", encoding="utf-8")) if q["gold_sources"] and not q["id"].startswith(("MEM-001b", "MEM-001c"))]
methods = {"words": lambda q: [by_id[c] for c in S.ranking_words(q)], "words + meaning": lambda q: [name(h["source_id"]) for h in S.search(q, 50)]}
if S._has_embeddings(): methods["meaning"] = lambda q: [by_id[c] for c in S.ranking_meaning(q)]
for label, method in methods.items():
    ranks, times = {}, []
    for q in questions:
        t = time.perf_counter(); found = list(dict.fromkeys(method(q["question"]))); times.append((time.perf_counter() - t) * 1000)
        gold = {name(s) for s in q["gold_sources"]}
        ranks[q["id"]] = next((i for i, d in enumerate(found, 1) if d in gold), None)
    n = len(ranks); hit = lambda k: round(sum(bool(r) and r <= k for r in ranks.values()) / n, 3)
    print(f"{label}: n={n} recall@1={hit(1)} recall@3={hit(3)} recall@5={hit(5)} MRR={sum(1 / r for r in ranks.values() if r) / n:.3f} "
          f"nDCG@10={sum(1 / math.log2(r + 1) for r in ranks.values() if r and r <= 10) / n:.3f} median={statistics.median(times):.0f} ms "
          f"not first: { {k: r for k, r in ranks.items() if r != 1} }")
