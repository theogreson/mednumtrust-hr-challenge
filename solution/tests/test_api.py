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
    assert client.post("/feedback", json=body).json() == {"ok": True}
    assert client.post("/feedback", json={**body, "user": {"employee_id": 43, "role": "employee"}}).status_code == 404

@pytest.mark.parametrize("table", ["public.employees", "public.employee_private", "public.app_config", "secure.salaries"])
def test_service_role_cannot_read_hr_data(table):
    with psycopg.connect(APP_URL) as con, pytest.raises(psycopg.errors.InsufficientPrivilege):
        con.execute(f"SELECT * FROM {table}")
