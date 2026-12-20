"""Chat page for demonstrations. It only calls the bot's public API (/chat, /feedback, /health) and changes nothing in it.

  python solution/demo/app.py        then open http://127.0.0.1:8600
  API_URL=http://127.0.0.1:8000      address of the bot

The page offers three fictional employees of the challenge data in place of a login. The browser sends a name from this list, never
an employee number or a role. A real company would put its own single sign-on here. The page listens on this computer only.
"""
import os, time
from pathlib import Path
from typing import Literal
import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

API = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
PEOPLE = {"salma": {"employee_id": 43, "role": "employee"}, "nathalie": {"employee_id": 29, "role": "manager"},
          "antoine": {"employee_id": 11, "role": "hr_admin"}}
HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'",
           "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}

app = FastAPI(title="MNT-RH demo page", docs_url=None, redoc_url=None, openapi_url=None)

class Ask(BaseModel):
    person: Literal["salma", "nathalie", "antoine"]
    session: str = Field(pattern=r"^[a-z0-9-]{8,60}$")
    message: str = Field(min_length=1, max_length=8000)

class Rate(BaseModel):
    person: Literal["salma", "nathalie", "antoine"]
    session: str = Field(pattern=r"^[a-z0-9-]{8,60}$")
    message_id: str = Field(max_length=60)
    rating: Literal[-1, 1]
    correction: str | None = Field(default=None, max_length=4000)

def call(method, path, body=None):
    try:
        r = httpx.request(method, API + path, json=body, timeout=60)
    except httpx.HTTPError:
        raise HTTPException(502, "The bot does not answer.")
    if r.status_code >= 400: raise HTTPException(502, f"The bot answered with error {r.status_code}.")
    return r.json()

def identity(q):
    return {"session_id": f"demo-{q.session}-{q.person}", "user": PEOPLE[q.person]}

@app.get("/", response_class=HTMLResponse)
def page():
    return HTMLResponse(Path(__file__).with_name("index.html").read_text(encoding="utf-8"), headers=HEADERS)

@app.post("/ask")
def ask(q: Ask):
    start = time.perf_counter()
    return {**call("POST", "/chat", {**identity(q), "message": q.message}), "seconds": round(time.perf_counter() - start, 2)}

@app.post("/rate")
def rate(q: Rate):
    return call("POST", "/feedback", {**identity(q), "message_id": q.message_id, "rating": q.rating, "correction": q.correction})

@app.get("/status")
def status(): return call("GET", "/health")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("DEMO_PORT", "8600")), log_level="warning")
