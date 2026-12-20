"""Train the Datrics knowledge base once, and save it in nl2sql/knowledge.json (arXiv:2506.12234, phase 1).

  train_kb.py            needs a model: about 7 calls. The bot then only reads the saved file.

Table documents: name, columns, keys and connected tables are read from data_dictionary.md by code, because they must be exact.
The model writes summary, purpose, dependencies and entities. It is asked VOTES times: an entity is "strong" when a majority agrees.
Examples: sources (V) and operations (O) are read from the SQL tree. The model writes the normalised question (N), entities (E),
main clause (M) and the paraphrases. Only schema, rules and public example questions are sent, never HR data.
"""
import json, re, sys, time
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sqlglot
from sqlglot import exp
from api import llm
from guardrails.input import plain
from nl2sql.validator import SCHEMA

SEED = Path(__file__).resolve().parents[2] / "data" / "nl2sql_seed"
OUT = Path(__file__).with_name("knowledge.json")
VOTES, RESTRICTED = 5, {"employee_private", "app_config"}
DOCS = """You document an HR database for a question-to-SQL system. For every table below, return JSON only:
{"table_name": {"summary": "one sentence", "purpose": "which questions it answers, one sentence", "dependencies_thoughts": "how it joins other tables, one sentence",
 "entities": ["6 to 10 business words, in French and English, that a person would use when asking about this table"]}}
Entities are short nouns (1 to 3 words), not column names."""
EXAMPLES = """For each numbered HR question with its SQL, return JSON only: {"1": {"normalized": "...", "entities": ["..."], "main_clause": "...", "details": ["..."], "paraphrases": ["...", "...", "...", "..."]}}
normalized: the question in English, short, with names, places, years, codes and numbers replaced by [PERSON], [SITE], [DEPARTMENT], [YEAR], [DATE], [CODE], [NUMBER].
entities: the business objects asked about. main_clause: the figure or list asked for, without filters. details: the filters and groupings.
paraphrases: 4 natural ways an employee could ask exactly the same thing with the same values: 2 in French, 2 in English, with different words."""

def ask(system, user, sample=None, max_tokens=4000):
    """One call, with the pause that the free quota needs. Saved answers (LLM_CACHE_DIR) are reused."""
    for attempt in range(4):
        start = time.time()
        out = llm.complete([{"role": "system", "content": system}, {"role": "user", "content": user}], json=True, max_tokens=max_tokens, timeout=60, sample=sample)
        if out:
            if not out["cached"]: time.sleep(max(0, (out["tokens_in"] + out["tokens_out"]) / 8000 * 60 - (time.time() - start) + 2))
            data = llm.read_json(out["text"])
            if data is not None: return data, out
            print("unreadable answer, asking again"); sample = (sample or 0) + 100; continue
        print("no model, waiting"); time.sleep(20)
    sys.exit("no usable answer")

def dictionary():
    """{table: (description, [{name, type, description}])}, without the restricted tables."""
    tables = {}
    for part in re.split(r"\n## ", (SEED / "data_dictionary.md").read_text(encoding="utf-8"))[1:]:
        name, body = part.split("\n", 1); name = name.strip()
        if name in RESTRICTED or name not in SCHEMA: continue
        columns = [dict(zip(("name", "type", "description"), (c.strip() for c in row))) for row in re.findall(r"^\| (\w+) \| ([^|]+) \| (.+?) \|$", body, re.M) if row[0] != "Field"]
        tables[name] = (body.split("|")[0].strip(), columns)
    return tables

def singular(text): return " ".join(re.sub(r"(?<=\w{4})(s|x)$", "", w) for w in plain(text).split())

def vote(samples):
    """{entity: share of the samples that gave it}. Plurals and accents do not count as differences."""
    seen = Counter(e for s in samples for e in {singular(str(e)) for e in s})
    return {e: round(n / len(samples), 2) for e, n in seen.most_common()}

def parse_sql(sql):
    """Sources (V) and operations (O) of a query, from its syntax tree."""
    tree = sqlglot.parse_one(sql, dialect="postgres")
    tables = sorted({t.name for t in tree.find_all(exp.Table)} & SCHEMA.keys())
    columns = sorted({c.name for c in tree.find_all(exp.Column)})
    found = {"count": exp.Count, "sum": exp.Sum, "average": exp.Avg, "min/max": (exp.Max, exp.Min), "group by": exp.Group, "order by": exp.Order, "limit": exp.Limit,
             "join": exp.Join, "filter": exp.Where, "subquery": exp.Subquery, "with": exp.With}
    return {"tables": tables, "columns": columns, "operations": [n for n, kind in found.items() if tree.find(kind)]}

def train():
    tables = dictionary(); text = "\n\n".join(f"## {n}\n{d}\n" + "\n".join(f"- {c['name']} ({c['type']}): {c['description']}" for c in cols) for n, (d, cols) in tables.items())
    samples, used = [], Counter()
    for i in range(VOTES):
        data, out = ask(DOCS, text, sample=i + 1); samples.append(data); used[out["model"]] += 1
        print(f"documents, vote {i + 1}: {len(data)} tables, {out['tokens_in']}+{out['tokens_out']} tokens", flush=True)
    documents = []
    for name, (description, columns) in tables.items():
        mine = [s[name] for s in samples if isinstance(s.get(name), dict)]; votes = vote([m.get("entities") or [] for m in mine])
        documents.append({"name": name, **{k: str(mine[0].get(k, "")) for k in ("summary", "purpose", "dependencies_thoughts")}, "description": description,
                          "keys": [c["name"] for c in columns if c["name"].endswith(("_id", "_code")) or c["name"] == "grade"],
                          "connected_tables": sorted({m for c in columns for m in re.findall(r"\b([a-z_]+)\.[a-z_]+\b", c["description"]) if m in SCHEMA and m != name}),
                          "columns": columns, "entities": votes, "strong_entities": [e for e, share in votes.items() if share > 0.5]})
    rows = [json.loads(l) for l in open(SEED / "examples.jsonl", encoding="utf-8") if l.strip()]; examples = []
    for start in range(0, len(rows), 9):
        part = rows[start:start + 9]
        data, out = ask(EXAMPLES, "\n\n".join(f"{i}. {r['question']}\nSQL: {r['sql']}" for i, r in enumerate(part, 1))); used[out["model"]] += 1
        print(f"examples {start + 1}-{start + len(part)}: {out['tokens_in']}+{out['tokens_out']} tokens", flush=True)
        examples += [{**r, **{k: data[str(i)][k] for k in ("normalized", "entities", "main_clause", "details", "paraphrases")}, **parse_sql(r["sql"])} for i, r in enumerate(part, 1)]
    # Domain instructions: an entity of the examples that always leads to the same tables
    links = {}
    for e in examples:
        for entity in e["entities"]: links.setdefault(singular(entity), []).append(set(e["tables"]))
    rules = [{"entity": k, "tables": sorted(set.intersection(*v)), "seen": len(v), "kind": "major" if len(v) > 1 else "minor"} for k, v in links.items() if set.intersection(*v)]
    OUT.write_text(json.dumps({"models": dict(used), "votes": VOTES, "documents": documents, "examples": examples, "entity_tables": rules}, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print("saved", OUT.name, len(documents), "documents,", len(examples), "examples,", len(rules), "entity links")

if __name__ == "__main__": train()
