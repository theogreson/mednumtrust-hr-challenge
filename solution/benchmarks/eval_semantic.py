"""Semantic chunking against the three stored strategies (report, section 3). Measure only: the bot uses "structure".

eval_semantic.py [--limits 80,90]     limit = percentile of the distance between neighbours above which the document is cut.
Headings are ignored, as in the usual semantic splitter: lines and sentences are compared with the next one (meaning vectors, two units
on each side), and the text is cut where the distance is among the largest, or after MAX words. The chunks are written to the local
database for the test and removed at the end. Same questions and metrics as eval_search.py. Writes results/semantic_comparison.json.
"""
import argparse, json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "solution"), str(HERE)]
import numpy as np, psycopg
import eval_search as E
from ingestion.chunking import _pieces
from ingestion.load import APP_URL
from ingestion.parse import documents
from rag.embed import MODEL, embed
S = E.S
MAX = 200

def semantic(doc_title, sections, limit):
    units = [(s["locator"], piece) for s in sections for piece in (*([s["title"]] if s["title"] else []), *_pieces(s["text"])) if piece.strip()]
    if len(units) < 3: return [(units[0][0], doc_title + "\n" + "\n".join(t for _, t in units))] if units else []
    texts = [t for _, t in units]
    sides = [" ".join(texts[max(0, i - 1):i + 1]) for i in range(1, len(texts))] + [" ".join(texts[i:i + 2]) for i in range(1, len(texts))]
    v = np.array([list(x) for x in embed(sides)]); v /= np.linalg.norm(v, axis=1, keepdims=True); n = len(texts) - 1
    distance = 1 - (v[:n] * v[n:]).sum(axis=1); cut = np.percentile(distance, limit)
    out, start, size = [], 0, len(texts[0].split())
    for i in range(1, len(units) + 1):
        if i == len(units) or distance[i - 1] >= cut or size + len(texts[i].split()) > MAX:
            out.append((units[start][0], doc_title + "\n" + "\n".join(texts[start:i]))); start, size = i, 0
        if i < len(units): size += len(texts[i].split())
    return out

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--limits", default="80,90"); ap.add_argument("--others", default="", help="also measure these stored strategies: structure,small,fixed"); a = ap.parse_args()
    names = {f"semantic-{x}": int(x) for x in a.limits.split(",")}; docs = list(documents()); qs = E.questions(); report = {}; mixed = {}
    remove = lambda con: con.execute("DELETE FROM app.chunks WHERE strategy = ANY(%s)", (list(names),))
    try:
        with psycopg.connect(APP_URL) as con:
            remove(con)
            for strategy, limit in names.items():
                rows = [(f"{m['source_id']}#{strategy}-{i}", m["source_id"], strategy, i, loc, text) for m, sections, _ in docs for i, (loc, text) in enumerate(semantic(m["title"], sections, limit))]
                titles = {m["source_id"]: {x["title"] for x in sections if x["title"]} for m, sections, _ in docs}
                # A title below the first line of text: the chunk holds the end of one section and the start of another.
                mixed[strategy] = sum(any(l in titles[r[1]] for l in r[-1].split("\n")[2:]) for r in rows)
                with con.cursor() as cur:
                    cur.executemany("INSERT INTO app.chunks (chunk_id, source_id, strategy, position, locator, content) VALUES (%s,%s,%s,%s,%s,%s)", rows)
                    cur.executemany("INSERT INTO app.chunk_embeddings (chunk_id, model, embedding) VALUES (%s,%s,%s::vector)", [(r[0], MODEL, str(list(map(float, v)))) for r, v in zip(rows, embed(r[-1] for r in rows))])
        for strategy in [*names, *filter(None, a.others.split(","))]:
            report[strategy] = {"index": E.index_size(strategy), "chunks_over_two_sections": mixed.get(strategy)}
            for label, reranker in (("hybrid", "none"), ("hybrid + reranker", S.RERANKER)):
                ranks, missed = [], {}
                for q in qs:
                    found = list(dict.fromkeys(E.name(h["source_id"]) for h in S.search(q["question"], 30, strategy, reranker=reranker)))
                    r = next((i for i, d in enumerate(found, 1) if d in q["gold"]), None); ranks.append(r)
                    if r != 1: missed[q["id"]] = r
                report[strategy][label] = E.scores(ranks) | {"not_first": missed}
                print(f"{strategy:<12} {label:<18}", {k: report[strategy][label][k] for k in ("recall@1", "recall@5", "mrr", "ndcg@10")}, flush=True)
            print(f"{strategy:<12} {report[strategy]['index']} over two sections: {mixed.get(strategy)}", report[strategy]["hybrid + reranker"]["not_first"], flush=True)
    finally:
        with psycopg.connect(APP_URL) as con: remove(con)
    (ROOT / "results").mkdir(exist_ok=True); (ROOT / "results/semantic_comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

if __name__ == "__main__": main()
