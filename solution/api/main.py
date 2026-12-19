"""HTTP API required by the challenge: POST /chat and POST /feedback."""
import os, time, uuid
from functools import lru_cache
from typing import Literal
from fastapi import FastAPI, HTTPException
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

APP_URL = os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")
app = FastAPI(title="MNT-RH Assistant")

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
    """PLACEHOLDER: the pipeline (guard, memory, router, SQL, documents) plugs in here."""
    return {"answer": "Je ne dispose pas encore de cette information.", "route": "placeholder"}

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/chat")
def chat(req: ChatIn):
    start, message_id = time.perf_counter(), uuid.uuid4()
    out = {"answer": "", "refused": False, "needs_clarification": False, "sql": None, "sql_result": None,
           "sources": [], "retrieved": [], "rewritten_question": req.message, **answer(req)}
    route = out.pop("route", None)
    with store().connection() as con:
        con.execute("""INSERT INTO app.interactions (message_id, session_id, employee_id, role, question,
            rewritten_question, route, answer, refused, needs_clarification, sql, retrieved, sources, latency_ms)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (message_id, req.session_id, req.user.employee_id, req.user.role, req.message, out["rewritten_question"],
             route, out["answer"], out["refused"], out["needs_clarification"], out["sql"], Jsonb(out["retrieved"]),
             Jsonb(out["sources"]), round((time.perf_counter() - start) * 1000)))
    return {**out, "message_id": str(message_id)}

@app.post("/feedback")
def feedback(req: FeedbackIn):
    with store().connection() as con:
        own = con.execute("SELECT 1 FROM app.interactions WHERE message_id=%s AND employee_id=%s",
                          (req.message_id, req.user.employee_id)).fetchone()
        if not own:
            raise HTTPException(404, "unknown message for this user")
        con.execute("INSERT INTO app.feedback (message_id, employee_id, role, rating, correction) VALUES (%s,%s,%s,%s,%s)",
                    (req.message_id, req.user.employee_id, req.user.role, req.rating, req.correction))
    return {"ok": True}
