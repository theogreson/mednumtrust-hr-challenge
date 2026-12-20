"""Search the current documents by words (BM25) and by meaning (embeddings), merge the two rankings, then optionally rerank.

strategy: which chunks to search (ingestion/chunking.py). Production uses "structure"; the others exist for the comparison (N11).
Reranking (N6): a cross-encoder reads the question with each of the first RERANK_DEPTH passages. RERANKER in .env names the model,
"none" turns it off. At question time the model is only read from the local cache (fetch_reranker() downloads it when the
documents are loaded); if it is not there, the merged order is kept and a single warning is logged.
"""
import logging, os, re, time
from functools import lru_cache
from psycopg_pool import ConnectionPool
from rank_bm25 import BM25Okapi
from api.language import detect
from guardrails.input import plain
from rag.embed import MODEL, embed_one

APP_URL = os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")
STOP = set("le la les l un une des de du d et ou a au aux en dans pour par sur avec est sont que qui quel quelle quels quelles combien je j ai mon ma mes me moi vous votre vos nous notre il elle ce cette se s y n ne pas plus the a an of to in on for and or is are do does i my me you your how what which when who much many get have can".split())
SAME = {"mensuel": "mois", "mensuelle": "mois", "mensuels": "mois", "annuelle": "annuel", "annuels": "annuel", "quotidien": "jour", "quotidienne": "jour",
        "journalier": "jour", "hebdomadaire": "semaine"}
# English questions on French documents: the word search needs the French word too. General HR vocabulary, not our test questions.
FRENCH = {k: v for line in """birth born=naissance; wedding marriage married=mariage; death funeral bereavement=deces; moving=demenagement; sick illness=maladie;
leave holiday vacation=conge; holidays=jour ferie; remote telework home=teletravail; allowance=indemnite; expense=frais; cap caps ceiling ceilings=plafond; refund reimbursed reimbursement=remboursement;
meal lunch=repas; voucher=titre restaurant; flight plane=avion; mileage=kilometrique; car=vehicule; probation=essai; notice=preavis; resign resignation=demission;
training course=formation; internship intern=stagiaire; apprentice=alternant; harassment harassed harass harassing bullying bullied=harcelement; password=mot passe; phishing=hameconnage; gift=cadeau;
health=sante; insurance=mutuelle; glasses=optique; dental teeth=dentaire; family=famille; salary pay=salaire; payslip=bulletin paie; bonus=prime; raise=augmentation;
overtime=heures supplementaires; seniority=anciennete; child children=enfant; maternity=maternite; paternity=paternite; council=cse; mobility=mobilite;
apply=postuler; abroad=etranger; device=materiel; laptop=ordinateur; interview=entretien""".replace("\n", " ").split(";") for k, v in [line.strip().split("=")]}
MIX = 60                           # usual constant of reciprocal rank fusion
STRATEGY = "structure"
# Measured in benchmarks/eval_search.py: depth 8 and the first 500 characters keep almost all of the gain at under 1 s on CPU.
RERANKER = os.getenv("RERANKER") or "BAAI/bge-reranker-v2-m3-int8"
RERANK_DEPTH, RERANK_CHARS = 8, 500
DEPTHS = (0, 2, 4, 8)              # values accepted in the RERANK_DEPTH setting of .env
_depth = RERANK_DEPTH              # lowered by warm_up() on a slow machine, or fixed by the RERANK_DEPTH setting
_depth_source = "default"          # "setting" or "timed" once warm_up() has run
_missing = set()                   # models that could not be loaded: not tried again
log = logging.getLogger("search")

@lru_cache(maxsize=None)
def pool():
    return ConnectionPool(APP_URL, min_size=1, max_size=4, open=True, timeout=5)

def words(text):
    """Words without accents, with a light cut of plural and verb endings."""
    found = (SAME.get(w, w) for w in re.findall(r"[a-z0-9]+", plain(text)) if w not in STOP)
    return [re.sub(r"(?<=\w{4})(es|s|x|e|er|ez)$", "", w) for w in found]

@lru_cache(maxsize=4)
def _index(strategy=STRATEGY):
    """Archived documents are left out here, so an old version can never be found."""
    with pool().connection() as con:
        rows = con.execute("SELECT c.chunk_id, c.source_id, c.locator, c.content FROM app.chunks c JOIN app.documents d USING (source_id) "
                           "WHERE d.status = 'published' AND c.strategy = %s ORDER BY c.chunk_id", (strategy,)).fetchall()
    if not rows: raise RuntimeError("no document loaded: run solution/db/init_db.py")
    chunks = [dict(zip(("chunk_id", "source_id", "locator", "content"), r)) for r in rows]
    return chunks, BM25Okapi([words(c["content"]) for c in chunks])

def unknown_words(question):
    """Longer words of the question that no current document contains, such as "sabbatique"."""
    known = _index()[1].idf
    return [w for w in words(question) if len(w) >= 6 and w not in known]

@lru_cache(maxsize=1)
def _french():
    return {w: words(v) for k, v in FRENCH.items() for w in words(k)}

def with_french(question):
    """The words of the question, plus the French HR words when it is in English ("car" or "course" mean something else in French)."""
    found = words(question)
    return found + [f for w in found for f in _french().get(w, [])] if detect(question) == "en" else found

def ranking_words(question, strategy=STRATEGY):
    chunks, bm25 = _index(strategy)
    scores = bm25.get_scores(with_french(question))
    return [chunks[i]["chunk_id"] for i in sorted(range(len(chunks)), key=lambda i: -scores[i]) if scores[i] > 0]

@lru_cache(maxsize=1)
def _has_embeddings():
    with pool().connection() as con:
        return con.execute("SELECT EXISTS (SELECT 1 FROM app.chunk_embeddings WHERE model = %s)", (MODEL,)).fetchone()[0]

def ranking_meaning(question, strategy=STRATEGY):
    if not _has_embeddings(): return []
    with pool().connection() as con:
        return [r[0] for r in con.execute(
            "SELECT c.chunk_id FROM app.chunk_embeddings e JOIN app.chunks c USING (chunk_id) JOIN app.documents d USING (source_id) "
            "WHERE d.status = 'published' AND c.strategy = %s AND e.model = %s ORDER BY e.embedding <=> %s::vector",
            (strategy, MODEL, str(embed_one(question))))]

@lru_cache(maxsize=2)
def _cross_encoder(name, download=False):
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    from rag.embed import CACHE
    return TextCrossEncoder(name, cache_dir=CACHE, local_files_only=not download)

def fetch_reranker():
    """Download the reranker ahead of time (called when the documents are loaded)."""
    if RERANKER != "none": _cross_encoder(RERANKER, download=True)

def depth_for(seconds):
    """How many passages to rerank, from the time measured for RERANK_DEPTH of them. 0 = keep the merged order.
    Time grows with the number of passages (benchmarks/eval_rerank_depth.py: 158, 361, 799 ms for 2, 4, 8 here). Depth 2 keeps most
    of the gain (new questions R@1 0.74 -> 0.91, depth 8: 0.96), and an answer may take 8 s without losing points: read 2 passages
    as long as they take about 6 s (24 s measured for 8), and give up only above that."""
    return RERANK_DEPTH if seconds <= 1.5 else RERANK_DEPTH // 2 if seconds <= 12 else RERANK_DEPTH // 4 if seconds <= 24 else 0

def depth_setting():
    """RERANK_DEPTH from .env (0, 2, 4 or 8), or None when it is empty or not one of those values (then the depth is timed)."""
    value = (os.getenv("RERANK_DEPTH") or "").strip()
    if not value: return None
    if value.isdigit() and int(value) in DEPTHS: return int(value)
    log.warning("reranker: RERANK_DEPTH=%r ignored (expected 0, 2, 4 or 8), timing the reranker instead", value)
    return None

def warm_up():
    """Load both models and measure the reranker on this machine: a slow processor gets fewer passages to read.
    RERANK_DEPTH in .env skips the measure: a machine busy at startup could otherwise choose 0 (R14: 58.6 s measured, 100 -> 94.31)."""
    global _depth, _depth_source
    _depth, setting = RERANK_DEPTH, depth_setting()
    question = "Combien de jours de congés payés puis-je reporter ?"
    hits = search(question, RERANK_DEPTH)                # loads everything
    if setting is not None:
        _depth, _depth_source = setting, "setting"
        log.warning("reranker: reading %d passages, from the RERANK_DEPTH setting (no timing)", _depth)
        return
    _depth_source = "timed"
    if not hits[0].get("reranked"):
        log.warning("reranker: not loaded, merged order kept"); return
    times = []
    for _ in range(2):
        t = time.perf_counter(); rerank(question, hits); times.append(time.perf_counter() - t)
    _depth = depth_for(min(times))
    log.warning("reranker: %.1f s for %d passages on this machine, reading %d (timed: set RERANK_DEPTH to fix it)", min(times), RERANK_DEPTH, _depth)

def rerank(question, hits, model=None):
    """Reorder the first RERANK_DEPTH hits by cross-encoder score; the rest keep their place."""
    model = model or RERANKER
    if model == "none" or model in _missing or len(hits) < 2 or not _depth: return hits
    try:
        head = hits[:_depth]
        scores = list(_cross_encoder(model).rerank(question, [h["content"][:RERANK_CHARS] for h in head]))
    except Exception as e:
        _missing.add(model); log.warning("reranker %s unavailable (%s): merged order kept", model, type(e).__name__); return hits
    order = sorted(range(len(head)), key=lambda i: -scores[i])
    return [{**head[i], "score": round(float(scores[i]), 4), "reranked": True} for i in order] + hits[len(head):]

def search(question, k=10, strategy=STRATEGY, reranker=None):
    by_words, by_meaning = ranking_words(question, strategy), ranking_meaning(question, strategy)
    scores = {}
    for ranking in (by_words, by_meaning):
        for position, chunk_id in enumerate(ranking[:30]):
            scores[chunk_id] = scores.get(chunk_id, 0) + 1 / (MIX + position + 1)
    merged = sorted(scores, key=lambda c: -scores[c])
    # The best 3 by meaning always stay near the top: word matches are misleading when the question and the document
    # are in different languages.
    order = list(dict.fromkeys(merged[:3] + by_meaning[:3] + merged))
    by_id = {c["chunk_id"]: c for c in _index(strategy)[0]}
    hits = [{**by_id[c], "score": round(scores[c], 5)} for c in order[:max(k, RERANK_DEPTH)]]
    return rerank(question, hits, reranker)[:k]
