"""Numbers for report sections 5 and 6. No model call.

  stability    share of votes that each kept entity got
  thresholds   similarity inside and between examples, and the three calibrated thresholds
  retrieval    level used, right tables found, and the effect of reranking, on the public and new SQL questions"""
import json, sys
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT / "solution"))
from nl2sql import retrieval as R
from nl2sql.answer import directory
from nl2sql.train_kb import parse_sql

def questions():
    for f in ("eval/questions_dev.jsonl", "solution/benchmarks/new_questions.jsonl"):
        for q in map(json.loads, open(ROOT / f, encoding="utf-8")):
            if q.get("gold_sql") and q["category"] != "hybrid" and not q["id"].startswith("LRN"): yield q["id"], q["question"], set(parse_sql(q["gold_sql"])["tables"])

def main():
    k = R.knowledge(); docs = k["documents"]
    strong = [s for d in docs for e, s in d["entities"].items() if e in d["strong_entities"]]; every = [s for d in docs for s in d["entities"].values()]
    print(f"entities: {len(every)} proposed, {len(strong)} strong, average agreement {sum(every) / len(every):.2f}, strong only {sum(strong) / len(strong):.2f}")
    c = R.calibrate(); print("intra", c["intra"], "\ninter", c["inter"], "\npairs", c["pairs"], {x: round(c[x], 3) for x in ("normalized", "main", "expanded")})
    names = [n[1:] for n in directory()]; rows = list(questions())
    for title, options in (("without reranking", {"rerank": False}), ("with reranking", {"rerank": True})):
        levels, first, three = Counter(), 0, 0
        for _, q, gold in rows:
            level, found, _ = R.find_examples(q, names, **options); levels[level] += 1
            first += gold <= set(found[0]["tables"]) | {"salaries", "current_salaries"} & gold; three += any(gold <= set(e["tables"]) for e in found)
        print(f"{title}: levels {dict(levels)}, first example uses all the right tables {first}/{len(rows)}, one of three {three}/{len(rows)}")
    for size in (2, 3, 4, 5):
        recall = precision = 0; missed = []
        for i, q, gold in rows:
            got = set(R.find_tables(q, names, R.find_examples(q, names, rerank=False)[1], size)); recall += len(gold & got) / len(gold); precision += len(gold & got) / len(got)
            if gold - got: missed.append((i, sorted(gold - got)))
        print(f"tables kept {size}: recall {recall / len(rows):.3f}, precision {precision / len(rows):.3f}, missed {missed}")
    for i, q, gold in rows:
        level, found, sim = R.find_examples(q, names); print(f"  {i} {level} {sim:.2f} | {q[:60]} -> {found[0]['question'][:60]}")

if __name__ == "__main__": main()
