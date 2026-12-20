"""R7 and R8 (docs/team/TODO.md): the full salary grid, and the number of remote days, through pipeline.respond with no model.

R7  "Quelle est la grille salariale publique ?" must give every grade G1..G8 with its minimum and maximum (today: only the
    G8 row in French, "I cannot find this" in English). A question on one grade still gets that grade only.
R8  "How many remote days can I take?" must give the row of the user's own job family from the remote-work policy v3
    (today: the English question quotes the working-hours / abroad passage).
Controls: a count of remote employees stays a database answer, and the abroad question is not answered with the weekly row.
Expected values are read at test time (data/hris/csv/salary_grid.csv, app.policy_remote_days), never copied here.
No xfail: these tests are meant to fail while the bugs exist.
"""
import csv, re, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import llm, pipeline
from guardrails.input import plain
from test_personal_general import USERS, applicable, cases, found, num, person
from test_data_traps import V3, V2_ONLY

GRID_DOC = "Grille_Salariale"
V2 = "politique-teletravail-v2"

@pytest.fixture
def no_model(monkeypatch): monkeypatch.setattr(llm, "complete", lambda *a, **k: None)

def ask(q, emp): return pipeline.respond(q, {"employee_id": emp, "role": USERS[emp]})

def grid():
    return {r["grade"]: (int(r["min_salary"]), int(r["max_salary"]))
            for r in csv.DictReader(open(ROOT / "data/hris/csv/salary_grid.csv", encoding="utf-8"))}

def flat(text):
    """'46 000', '46,000', '46.000', '46 000 €' -> '46000': thousands separators removed, so num() matches."""
    return re.sub(r"(?<=\d)[ \u00a0\u202f,.](?=\d{3}(?!\d))", "", text)

def has_grade(answer, grade, lo, hi):
    t = flat(answer)
    return bool(re.search(rf"\b{grade}\b", t, re.I) and re.search(num(lo), t) and re.search(num(hi), t))

def grid_source(out):
    return any(GRID_DOC in s.get("source_id", "") for s in out["sources"]) or "salary_grid" in (out.get("sql") or "")

def ids(qs): return [pytest.param(q, emp, id=f"{lang}{i}-{emp}") for lang, i, q in qs for emp in USERS]

# ---------- R7. The full grid ----------
GRID_ASK = [("fr", 1, "Quelle est la grille salariale publique ?"), ("fr", 2, "Donne-moi la grille des salaires"),
            ("en", 1, "Show me the salary grid"), ("en", 2, "What are the salary ranges for all grades?")]

def test_grid_has_eight_grades():
    """Setup check: the CSV holds G1..G8, and the ranges differ."""
    g = grid()
    assert sorted(g) == [f"G{i}" for i in range(1, 9)]
    assert len(set(g.values())) == 8

@pytest.mark.parametrize("q,emp", ids(GRID_ASK))
def test_r7_full_grid_gives_every_grade(no_model, q, emp):
    out = ask(q, emp)
    assert not out["refused"], out["answer"]
    missing = [g for g, (lo, hi) in grid().items() if not has_grade(out["answer"], g, lo, hi)]
    assert not missing, (missing, out["answer"])
    assert grid_source(out), (out["sources"], out.get("sql"))

ONE_GRADE = [("fr", 1, "Quelle est la fourchette du grade G5 ?", "G5"), ("en", 1, "Salary range for grade G3?", "G3")]

@pytest.mark.parametrize("q,emp,grade", [pytest.param(q, emp, g, id=f"{lang}-{g}-{emp}") for lang, i, q, g in ONE_GRADE for emp in USERS])
def test_r7_one_grade_stays_one_grade(no_model, q, emp, grade):
    out = ask(q, emp)
    assert not out["refused"], out["answer"]
    lo, hi = grid()[grade]
    assert has_grade(out["answer"], grade, lo, hi), out["answer"]
    shown = set(re.findall(r"\bG[1-8]\b", out["answer"]))
    assert len(shown) < 8, ("the whole grid for one grade", out["answer"])

# ---------- R8. Remote days ----------
REMOTE_ASK = [("fr", 1, "Combien de jours de télétravail puis-je prendre ?"), ("en", 1, "How many remote days can I take?"),
              ("en", 2, "Remote days: how many can I take per week?"), ("en", 3, "How many days per week can I work from home?")]

@pytest.mark.parametrize("emp", USERS)
def test_remote_expected_row_exists(emp):
    """Setup check: each user maps to one row of app.policy_remote_days (via employees -> job_positions.job_family)."""
    assert applicable("remote", emp), person(emp)["family"]

@pytest.mark.parametrize("q,emp", ids(REMOTE_ASK))
def test_r8_remote_days_give_the_users_row(no_model, q, emp):
    out = ask(q, emp)
    assert not out["refused"], out["answer"]
    mine = applicable("remote", emp)
    case = next(c for c in cases("remote") if c[0] == mine)
    assert found(out["answer"], case), (mine, out["answer"])
    assert any(s.get("source_id", "").endswith(V3) for s in out["sources"]), out["sources"]
    assert all(V2 not in s.get("source_id", "") for s in out["sources"]), out["sources"]
    for v in V2_ONLY: assert v not in out["answer"], v

# ---------- controls ----------
def test_control_remote_headcount_stays_sql(no_model):
    out = ask("How many employees work remotely?", 11)
    assert not out["refused"], out["answer"]
    assert out.get("sql"), (out["route"], out["answer"])

@pytest.mark.parametrize("emp", USERS)
def test_control_abroad_is_not_the_weekly_row(no_model, emp):
    out = ask("Combien de jours de télétravail à l'étranger ?", emp)
    assert not out["refused"], out["answer"]
    t = plain(out["answer"])
    assert not re.search(r"jours max ?/ ?semaine|max days per week", t), out["answer"]
    assert not any(re.search(label, t) for k, label, _ in cases("remote")), ("a job-family row", out["answer"])
