"""HTTP API required by the challenge: POST /chat and POST /feedback."""
import logging, os, time, uuid
from functools import lru_cache
from typing import Literal
from fastapi import FastAPI, HTTPException
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field
from api.pipeline import respond
from memory.learning import learn

log = logging.getLogger("api")

APP_URL = os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")

app = FastAPI(title="MNT-RH Assistant")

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
        return {"answer": "Une erreur est survenue, je ne dispose pas de la réponse. Réessayez plus tard.", "route": "error"}

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/chat")
def chat(req: ChatIn):
    start, message_id = time.perf_counter(), uuid.uuid4()
    out = {"answer": "", "refused": False, "needs_clarification": False, "sql": None, "sql_result": None,
           "sources": [], "retrieved": [], "rewritten_question": req.message, **answer(req)}
    route, trace = out.pop("route", None), out.pop("trace", {})
    calls = [trace.get("sql") or {}, trace.get("docs") or {}, trace.get("rewrite") or {}]
    models = [m for c in calls for m in c.get("models", [c["model"]] if c.get("model") else [])]
    with store().connection() as con:
        con.execute("""INSERT INTO app.interactions (message_id, session_id, employee_id, role, question,
            rewritten_question, route, answer, refused, needs_clarification, sql, retrieved, sources, guardrail, model,
            tokens_in, tokens_out, latency_ms)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (message_id, req.session_id, req.user.employee_id, req.user.role, req.message, out["rewritten_question"],
             route, out["answer"], out["refused"], out["needs_clarification"], out["sql"], Jsonb(out["retrieved"]),
             Jsonb(out["sources"]), Jsonb(trace), ",".join(models) or None,
             sum(c.get("tokens_in", 0) for c in calls), sum(c.get("tokens_out", 0) for c in calls), round((time.perf_counter() - start) * 1000)))
    return {**out, "message_id": str(message_id)}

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
