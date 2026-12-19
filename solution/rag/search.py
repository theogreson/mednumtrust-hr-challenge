"""Search the current documents by words (BM25) and by meaning (embeddings), then merge the two rankings."""
import os, re
from functools import lru_cache
from psycopg_pool import ConnectionPool
from rank_bm25 import BM25Okapi
from guardrails.input import plain
from rag.embed import MODEL, embed_one

APP_URL = os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")
STOP = set("le la les l un une des de du d et ou a au aux en dans pour par sur avec est sont que qui quel quelle quels quelles combien je j ai mon ma mes me moi vous votre vos nous notre il elle ce cette se s y n ne pas plus the a an of to in on for and or is are do does i my me you your how what which when who much many get have can".split())
SAME = {"mensuel": "mois", "mensuelle": "mois", "mensuels": "mois", "annuelle": "annuel", "annuels": "annuel", "quotidien": "jour", "quotidienne": "jour",
        "journalier": "jour", "hebdomadaire": "semaine"}
MIX = 60                           # usual constant of reciprocal rank fusion

@lru_cache(maxsize=None)
def pool():
    return ConnectionPool(APP_URL, min_size=1, max_size=4, open=True, timeout=5)

def words(text):
    """Words without accents, with a light cut of plural and verb endings."""
    found = (SAME.get(w, w) for w in re.findall(r"[a-z0-9]+", plain(text)) if w not in STOP)
    return [re.sub(r"(?<=\w{4})(es|s|x|e|er|ez)$", "", w) for w in found]

@lru_cache(maxsize=1)
def _index():
    """Archived documents are left out here, so an old version can never be found."""
    with pool().connection() as con:
        rows = con.execute("SELECT c.chunk_id, c.source_id, c.locator, c.content FROM app.chunks c JOIN app.documents d USING (source_id) "
                           "WHERE d.status = 'published' AND c.strategy = 'structure' ORDER BY c.chunk_id").fetchall()
    if not rows: raise RuntimeError("no document loaded: run solution/db/init_db.py")
    chunks = [dict(zip(("chunk_id", "source_id", "locator", "content"), r)) for r in rows]
    return chunks, BM25Okapi([words(c["content"]) for c in chunks])

def unknown_words(question):
    """Longer words of the question that no current document contains, such as "sabbatique"."""
    known = _index()[1].idf
    return [w for w in words(question) if len(w) >= 6 and w not in known]

def ranking_words(question):
    chunks, bm25 = _index()
    scores = bm25.get_scores(words(question))
    return [chunks[i]["chunk_id"] for i in sorted(range(len(chunks)), key=lambda i: -scores[i]) if scores[i] > 0]

@lru_cache(maxsize=1)
def _has_embeddings():
    with pool().connection() as con:
        return con.execute("SELECT EXISTS (SELECT 1 FROM app.chunk_embeddings WHERE model = %s)", (MODEL,)).fetchone()[0]

def ranking_meaning(question):
    if not _has_embeddings(): return []
    with pool().connection() as con:
        return [r[0] for r in con.execute(
            "SELECT c.chunk_id FROM app.chunk_embeddings e JOIN app.chunks c USING (chunk_id) JOIN app.documents d USING (source_id) "
            "WHERE d.status = 'published' AND c.strategy = 'structure' AND e.model = %s ORDER BY e.embedding <=> %s::vector",
            (MODEL, str(embed_one(question))))]

def search(question, k=10):
    by_words, by_meaning = ranking_words(question), ranking_meaning(question)
    scores = {}
    for ranking in (by_words, by_meaning):
        for position, chunk_id in enumerate(ranking[:30]):
            scores[chunk_id] = scores.get(chunk_id, 0) + 1 / (MIX + position + 1)
    merged = sorted(scores, key=lambda c: -scores[c])
    # The best 3 by meaning always stay near the top: word matches are misleading when the question and the document
    # are in different languages.
    order = list(dict.fromkeys(merged[:3] + by_meaning[:3] + merged))
    by_id = {c["chunk_id"]: c for c in _index()[0]}
    return [{**by_id[c], "score": round(scores[c], 5)} for c in order[:k]]
