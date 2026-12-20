"""The demonstration page: it passes questions on, and cannot be used to claim another identity or to run code from an answer."""
import re, sys
from pathlib import Path
import httpx, pytest
from fastapi.testclient import TestClient
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo import app as demo

client = TestClient(demo.app)
Q = {"person": "salma", "session": "abcdef123456", "message": "Bonjour"}

@pytest.fixture
def bot(monkeypatch):
    sent = []
    def request(method, url, json=None, timeout=None):
        sent.append((method, url, json)); return httpx.Response(200, json={"answer": "ok"})
    monkeypatch.setattr(demo.httpx, "request", request); return sent

@pytest.mark.parametrize("person,user", [("salma", (43, "employee")), ("nathalie", (29, "manager")), ("antoine", (11, "hr_admin"))])
def test_the_server_decides_the_identity(bot, person, user):
    """An employee number or a role sent by the browser is ignored."""
    r = client.post("/ask", json={**Q, "person": person, "user": {"employee_id": 1, "role": "hr_admin"}, "role": "hr_admin"})
    assert r.status_code == 200 and bot[0][1].endswith("/chat") and r.json()["seconds"] >= 0
    assert bot[0][2]["user"] == {"employee_id": user[0], "role": user[1]} and bot[0][2]["session_id"] == f"demo-abcdef123456-{person}"

@pytest.mark.parametrize("bad", [{"person": "rayan"}, {"session": "x"}, {"session": "../../etc/passwd"}, {"message": ""}, {"message": "a" * 8001}])
def test_bad_requests_never_reach_the_bot(bot, bad):
    assert client.post("/ask", json={**Q, **bad}).status_code == 422 and not bot

def test_feedback_is_passed_on(bot):
    r = client.post("/rate", json={"person": "salma", "session": "abcdef123456", "message_id": "m1", "rating": -1, "correction": "Un « Pionnier » est ..."})
    assert r.status_code == 200 and bot[0][1].endswith("/feedback") and bot[0][2]["rating"] == -1 and bot[0][2]["user"]["employee_id"] == 43

def test_a_stopped_bot_gives_a_clear_message(monkeypatch):
    def request(*a, **k): raise httpx.ConnectError("refused")
    monkeypatch.setattr(demo.httpx, "request", request)
    r = client.post("/ask", json=Q); assert r.status_code == 502 and "does not answer" in r.json()["detail"]

def test_the_page_works_offline_and_writes_answers_as_text():
    r = client.get("/"); assert r.status_code == 200 and "default-src 'none'" in r.headers["content-security-policy"]
    assert not re.search(r"https?://", r.text), "nothing may be loaded from the internet"
    assert not re.search(r"innerHTML|insertAdjacentHTML|document\.write|\beval\(", r.text)
