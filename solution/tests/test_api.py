import sys
from pathlib import Path
import psycopg, pytest
from fastapi.testclient import TestClient
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api.main import APP_URL, app

client = TestClient(app)
ME = {"employee_id": 35, "role": "employee"}
ask = lambda **k: client.post("/chat", json={"session_id": "test", "user": ME, "message": "Bonjour", **k})

def test_service_role_can_use_vectors():
    """Needs the vector type without access to schema public (error E12)."""
    with psycopg.connect(APP_URL) as con:
        assert con.execute("SELECT '[1,0]'::vector <=> '[1,0]'::vector").fetchone()[0] == 0

def test_contract():
    assert set(ask().json()) == {"answer", "refused", "needs_clarification", "sql", "sql_result", "sources",
                                 "retrieved", "rewritten_question", "message_id"}

def test_unknown_role_is_rejected():
    assert ask(user={"employee_id": 1, "role": "root"}).status_code == 422

def test_feedback_only_on_own_message():
    body = {"session_id": "test", "user": ME, "message_id": ask().json()["message_id"], "rating": 1}
    assert client.post("/feedback", json=body).json()["ok"]
    assert client.post("/feedback", json={**body, "user": {"employee_id": 43, "role": "employee"}}).status_code == 404

@pytest.mark.parametrize("table", ["public.employees", "public.employee_private", "public.app_config", "secure.salaries"])
def test_service_role_cannot_read_hr_data(table):
    with psycopg.connect(APP_URL) as con, pytest.raises(psycopg.errors.InsufficientPrivilege):
        con.execute(f"SELECT * FROM {table}")

# ---------- strict review R15, R16 ----------
def test_an_answer_survives_a_failed_log(monkeypatch):
    from api import main
    def broken(): raise psycopg.OperationalError("disk full")
    monkeypatch.setattr(main, "store", broken)
    r = ask(); assert r.status_code == 200 and r.json()["answer"] and r.json()["message_id"]

@pytest.mark.parametrize("message,start", [("How many vacation days do I have left?", "Something went wrong"), ("Combien de jours de congés me reste-t-il ?", "Une erreur")])
def test_internal_errors_are_in_the_users_language(monkeypatch, message, start):
    from api import main
    def broken(*a): raise RuntimeError("boom")
    monkeypatch.setattr(main, "respond", broken)
    assert ask(message=message).json()["answer"].startswith(start)

def test_health_says_what_works(monkeypatch):
    from api import main
    r = client.get("/health"); body = r.json()
    assert r.status_code == 200 and body["ok"] and body["passages"] > 100 and {"model", "reranker", "passages_reranked"} <= body.keys()
    def broken(): raise psycopg.OperationalError("down")
    monkeypatch.setattr(main, "store", broken); r = client.get("/health"); assert r.status_code == 503 and not r.json()["ok"]

@pytest.mark.parametrize("depth,source", [(8, "setting"), (0, "timed")])
def test_health_shows_reranker_depth_and_its_source(monkeypatch, depth, source):
    from rag import search
    monkeypatch.setattr(search, "_depth", depth); monkeypatch.setattr(search, "_depth_source", source)
    body = client.get("/health").json()
    assert body["ok"] is True and (body["reranker_depth"], body["depth_source"], body["passages_reranked"]) == (depth, source, depth)
