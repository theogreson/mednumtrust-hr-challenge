"""HTTP API required by the challenge: POST /chat and POST /feedback."""
import logging, os, threading, time, uuid
from functools import lru_cache
from typing import Literal
import psycopg
from fastapi import FastAPI, HTTPException, Response
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel, Field
from api import llm
from api.language import detect
from api.pipeline import respond
from memory.learning import learn

log = logging.getLogger("api")
ERROR = {"fr": "Une erreur est survenue, je ne dispose pas de la réponse. Réessayez plus tard.",
         "en": "Something went wrong and I do not have the answer. Please try again later."}

APP_URL = os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")

app = FastAPI(title="MNT-RH Assistant")

@app.on_event("startup")
def test_model():
    """In the background: a slow or wrong address must not delay the start."""
    threading.Thread(target=llm.check_model, daemon=True).start()

@app.on_event("startup")
def warm_up():
    """Load the search models before accepting questions: /health must not say "ready" while the first answer would take 40 s."""
    try:
        from rag.search import warm_up as load_search
        load_search()
    except Exception:
        log.warning("search warm-up failed", exc_info=True)
    try:
        from nl2sql.retrieval import calibrate
        calibrate()                          # vectors of the SQL examples and tables
    except Exception:
        log.warning("SQL retrieval warm-up failed: examples will be matched by words", exc_info=True)

@lru_cache(maxsize=None)
def store():
    return ConnectionPool(APP_URL, min_size=1, max_size=8, open=True, timeout=5)

class User(BaseModel):
    employee_id: int
    role: Literal["employee", "manager", "hr_admin"]

class ChatIn(BaseModel):
    session_id: str = Field(max_length=200)
    user: User
    message: str = Field(max_length=8000)

class FeedbackIn(BaseModel):
    session_id: str = Field(max_length=200)
    user: User
    message_id: uuid.UUID
    rating: int | None = None
    correction: str | None = Field(default=None, max_length=4000)

def answer(req: ChatIn) -> dict:
    try:
        return respond(req.message, req.user.model_dump(), req.session_id)
    except Exception:                       # never show an internal error to the user
        log.exception("pipeline failed")
        return {"answer": ERROR[detect(req.message)], "route": "error"}

@app.get("/health")
def health(response: Response):
    """ok: questions can be answered. The rest explains slow or modest answers: which model answers, or why none does."""
    from rag import search
    try:
        with store().connection() as con: passages = con.execute("SELECT COUNT(*) FROM app.chunks").fetchone()[0]
    except (psycopg.Error, PoolTimeout):
        response.status_code = 503
        return {"ok": False, "database": False}
    return {"ok": True, "database": True, "passages": passages, "model": llm.status(),
            "reranker": "none" if search.RERANKER == "none" or search.RERANKER in search._missing else search.RERANKER,
            "passages_reranked": search._depth, "reranker_depth": search._depth, "depth_source": search._depth_source}

@app.post("/chat")
def chat(req: ChatIn):
    start, message_id = time.perf_counter(), uuid.uuid4()
    out = {"answer": "", "refused": False, "needs_clarification": False, "sql": None, "sql_result": None,
           "sources": [], "retrieved": [], "rewritten_question": req.message, **answer(req)}
    route, trace = out.pop("route", None), out.pop("trace", {})
    log_answer(req, out, route, trace, message_id, start)
    return {**out, "message_id": str(message_id)}

def log_answer(req, out, route, trace, message_id, start):
    calls = [trace.get("sql") or {}, trace.get("docs") or {}, trace.get("rewrite") or {}]
    models = [m for c in calls for m in c.get("models", [c["model"]] if c.get("model") else [])]
    try:
        with store().connection() as con:
            con.execute("""INSERT INTO app.interactions (message_id, session_id, employee_id, role, question,
                rewritten_question, route, answer, refused, needs_clarification, sql, retrieved, sources, guardrail, model,
                tokens_in, tokens_out, latency_ms)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (message_id, req.session_id, req.user.employee_id, req.user.role, req.message, out["rewritten_question"],
                 route, out["answer"], out["refused"], out["needs_clarification"], out["sql"], Jsonb(out["retrieved"]),
                 Jsonb(out["sources"]), Jsonb(trace), ",".join(models) or None,
                 sum(c.get("tokens_in", 0) for c in calls), sum(c.get("tokens_out", 0) for c in calls), round((time.perf_counter() - start) * 1000)))
    except (psycopg.Error, PoolTimeout):        # the answer matters more than its log line
        log.exception("the answer could not be logged")

@app.post("/feedback")
def feedback(req: FeedbackIn):
    with store().connection() as con:
        own = con.execute("SELECT question FROM app.interactions WHERE message_id=%s AND employee_id=%s",
                          (req.message_id, req.user.employee_id)).fetchone()
        if not own:
            raise HTTPException(404, "unknown message for this user")
        outcome = learn(req.user.model_dump(), own[0], req.correction) if (req.correction or "").strip() else "rating only"
        # A refused correction is logged without its text: it may contain private data.
        con.execute("INSERT INTO app.feedback (message_id, employee_id, role, rating, correction, outcome) VALUES (%s,%s,%s,%s,%s,%s)",
                    (req.message_id, req.user.employee_id, req.user.role, req.rating,
                     None if outcome.startswith("rejected") else req.correction, outcome))
    return {"ok": True, "outcome": outcome}
