"""Datrics phase 2: find the examples and tables that help with a question. Runs locally: no model call.

Examples, in progressive levels. The first level that finds something wins:
  exact        the same question
  normalized   names, places and dates replaced, similarity above what 95 % of unrelated examples reach
  main clause  same, with the main clause added, above 99 % of unrelated examples
  expanded     close to any paraphrase, above what 99 % of true paraphrases reach
  none         documentation-driven: the table documents lead, the nearest examples only show the style
The level says how sure we are; the order always comes from the closest wording of each example.
The thresholds are measured on our own embedding model by calibrate(), never typed in.
"""
import json, logging, os, re
from functools import lru_cache
from pathlib import Path
import numpy as np
from guardrails.input import plain
from nl2sql.rules import DEPARTMENTS, SITES, MONTH

FILE = Path(__file__).with_name("knowledge.json")
log = logging.getLogger("retrieval")

@lru_cache(maxsize=1)
def knowledge(): return json.loads(FILE.read_text(encoding="utf-8"))

def normalize(question, names=()):
    """Replace what changes from one question to the next, as in the training (the order matters: people before places)."""
    text = plain(question)
    for variants in names:
        for n in variants:
            if n in text: text = re.sub(rf"\b{re.escape(n)}\b", "[person]", text)
    text = re.sub(r"\bmnt-\d+\b", "[code]", text)
    for pattern, slot in [*((p, "[site]") for p in SITES.values()), *((p, "[department]") for p in DEPARTMENTS.values())]: text = re.sub(pattern, slot, text)
    text = re.sub(rf"\b(1er |1 )?({MONTH}) (20\d\d)\b", "[date]", text)
    text = re.sub(r"\b20\d\d\b", "[year]", text); text = re.sub(r"\bg[1-8]\b", "[grade]", text)
    return re.sub(r"\b\d+\b", "[number]", text)

def _unit(texts):
    from rag.embed import embed
    m = np.array(embed(texts), dtype=float)
    return m / np.linalg.norm(m, axis=1, keepdims=True)

@lru_cache(maxsize=1)
def _space():
    """Vectors of every example (several wordings each) and every table document (four facets each)."""
    k = knowledge(); clouds, owner = [], []
    for i, e in enumerate(k["examples"]):
        for text in [e["question"], *e["paraphrases"]]: clouds.append(normalize(text)); owner.append(i)
    facets, table = [], []
    for d in k["documents"]:
        for text in (f"{d['summary']} {d['purpose']}", ", ".join(d["strong_entities"]) or d["name"], d["name"].replace("_", " "), "linked to " + ", ".join(d["connected_tables"])):
            facets.append(text); table.append(d["name"])
    return {"cloud": _unit(clouds), "owner": np.array(owner), "normalized": _unit([e["normalized"] for e in k["examples"]]),
            "main": _unit([f"{e['normalized']} {e['main_clause']}" for e in k["examples"]]), "facets": _unit(facets), "table": table}

@lru_cache(maxsize=1)
def calibrate():
    """Similarity between wordings of the same example (intra) and of different examples (inter), and the three thresholds."""
    s = _space(); sims = s["cloud"] @ s["cloud"].T; same = s["owner"][:, None] == s["owner"][None, :]; upper = np.triu(np.ones_like(same), 1).astype(bool)
    intra, inter = sims[same & upper], sims[~same & upper]
    far = s["owner"][:, None] != np.arange(len(s["normalized"]))[None, :]
    normal, main = (s["cloud"] @ s["normalized"].T)[far], (s["cloud"] @ s["main"].T)[far]
    q = lambda v: {f"p{p:02d}": round(float(np.percentile(v, p)), 3) for p in (1, 5, 50, 95, 99)}
    return {"normalized": float(np.percentile(normal, 95)), "main": float(np.percentile(main, 99)), "expanded": float(np.percentile(intra, 1)),
            "intra": q(intra), "inter": q(inter), "pairs": (len(intra), len(inter))}

def find_examples(question, names=(), k=3, skip=None, rerank=False):
    """(level, examples, best similarity). `skip` leaves one example out, to measure without cheating.
    Reranking is off: measured without a clear gain (right first example 13 to 11 of 23, right among three 16 to 17)."""
    examples, s, t = knowledge()["examples"], _space(), calibrate()
    allowed = [i for i in range(len(examples)) if i != skip]
    for i in allowed:
        if plain(examples[i]["question"]).rstrip(" ?;.") == plain(question).rstrip(" ?;."): return "exact", [examples[i]], 1.0
    v = _unit([normalize(question, names)])[0]
    cloud = s["cloud"] @ v; best = np.array([cloud[s["owner"] == i].max() for i in range(len(examples))])
    near = sorted(allowed, key=lambda i: -best[i])      # ranked on all wordings: better than the English normalized form alone (eval_kb.py)
    for level, scores, limit in (("normalized", s["normalized"] @ v, t["normalized"]), ("main clause", s["main"] @ v, t["main"]), ("expanded", best, t["expanded"])):
        hits = [i for i in near if scores[i] >= limit]
        if not hits: continue
        order = _rerank(question, hits[:6], examples) if level == "expanded" and rerank and len(hits) > 1 else near
        return level, [examples[i] for i in list(dict.fromkeys(order + near))[:k]], float(max(scores[i] for i in hits))
    return "none", [examples[i] for i in near[:k]], float(best[near[0]])

def _rerank(question, ids, examples):
    from rag import search as S
    if S.RERANKER == "none" or S.RERANKER in S._missing or not S._depth: return ids
    try:
        scores = list(S._cross_encoder(S.RERANKER).rerank(question, [examples[i]["question"] for i in ids]))
        return [i for _, i in sorted(zip(scores, ids), key=lambda x: -x[0])]
    except Exception as e:
        log.warning("example reranking skipped (%s)", type(e).__name__); return ids

def find_tables(question, names=(), examples=(), k=4):
    """Tables that matter, most useful first: entity links, then the examples' tables, then the closest documents."""
    text, s = " " + re.sub(r"\W+", " ", plain(question)) + " ", _space()
    scores = {}
    for name, sim in zip(s["table"], s["facets"] @ _unit([normalize(question, names)])[0]): scores[name] = max(scores.get(name, 0), float(sim))
    for rule in knowledge()["entity_tables"]:
        if rule["kind"] == "major" and re.search(rf" {re.escape(rule['entity'])}(s|x)? ", text):
            for t in rule["tables"]: scores[t] = scores.get(t, 0) + 0.15
    for d in knowledge()["documents"]:
        if any(re.search(rf" {re.escape(e)}(s|x)? ", text) for e in d["strong_entities"]): scores[d["name"]] += 0.25
    for rank, e in enumerate(examples[:2]):
        for t in e["tables"]: scores[t] = scores.get(t, 0) + (0.2 if rank == 0 else 0.1)
    return sorted(scores, key=lambda t: -scores[t])[:k]

def table_notes(tables):
    """Short column notes for the prompt: only the columns whose description says more than the name."""
    docs = {d["name"]: d for d in knowledge()["documents"]}; lines = []
    for t in tables:
        if t not in docs: continue
        useful = [f"{c['name']}: {c['description']}" for c in docs[t]["columns"] if not re.match(r"(Identifier|Relates to|First name|Last name|City)", c["description"])]
        lines.append(f"{t}: {docs[t]['description']}\n  " + "\n  ".join(useful))
    return "\n".join(lines)
