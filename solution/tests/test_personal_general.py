"""N-H: matched pairs, a personal question ("What can I take?") and a general one ("What is the general rule?").

For every policy that depends on the person (remote days by job family, seniority days, probation by grade or contract,
hotel caps by city, RTT by grade), and for the jury's users 43, 29 and 11, in French and English, through pipeline.respond
with no model:
  personal  the answer gives the value of the row that applies to this user (and, for tables, no other row's label);
  general   the answer gives the rule for at least two cases, did not read the user's facts, and holds no private data;
  future    when the right answer depends on a date still to come (next seniority bracket) or on one computed from the
            hire date (end of probation), the answer says when.
Expected values are computed at test time from data/hris/csv and the typed policy views (app.policy_*), never copied here.
Known bot defects are xfail(strict=True): once fixed, the test fails until the mark is removed.
"""
import csv, re, sys
from datetime import date
from functools import lru_cache
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from api import llm, pipeline
from guardrails.input import plain
from rag.search import pool

CSV = ROOT / "data/hris/csv"
USERS = {43: "employee", 29: "manager", 11: "hr_admin"}
TOPICS = ("remote", "seniority", "probation", "hotel", "rtt")
TODAY = date(2026, 12, 1)            # the date the bot uses (rag/answer.py)
PERSONAL = {
    "remote": ("Combien de jours de télétravail ai-je droit ?", "How many remote days can I take?"),
    "seniority": ("Combien de jours supplémentaires d'ancienneté ai-je ?", "How many extra seniority days do I get?"),
    "probation": ("Quelle est la durée de ma période d'essai ?", "How long is my probation period?"),
    "hotel": ("Quel est mon plafond de remboursement pour une nuit d'hôtel ?", "What is my hotel night reimbursement cap?"),
    "rtt": ("Combien de jours de RTT ai-je par an ?", "How many RTT days do I get per year?")}
GENERAL = {
    "remote": ("Quelle est la règle générale pour le nombre de jours de télétravail ?", "What is the general rule for the number of remote work days?"),
    "seniority": ("Quelle est la règle générale pour les jours d'ancienneté ?", "What is the general rule for seniority leave days?"),
    "probation": ("Quelle est la règle générale pour la durée de la période d'essai ?", "What is the general rule for the probation period?"),
    "hotel": ("Quelle est la règle générale pour les plafonds de remboursement d'hôtel ?", "What is the general rule for hotel expense caps?"),
    "rtt": ("Quelle est la règle générale pour les RTT ?", "What is the general rule for RTT days?")}
FUTURE = {
    "next_seniority": ("Quand aurai-je droit à plus de jours d'ancienneté ?", "When will I get more seniority days?"),
    "probation_end": ("Ma période d'essai est-elle terminée ?", "Is my probation period over?")}

# ---------- expected values, from the CSVs and the policy views ----------
def rows(name): return list(csv.DictReader(open(CSV / f"{name}.csv", encoding="utf-8")))

@lru_cache(maxsize=None)
def person(emp_id):
    e = next(r for r in rows("employees") if int(r["employee_id"]) == emp_id)
    p = next(r for r in rows("job_positions") if r["position_id"] == e["position_id"])
    s = next(r for r in rows("sites") if r["site_id"] == e["site_id"])
    pay = [r for r in rows("salaries") if int(r["employee_id"]) == emp_id]
    private = next(r for r in rows("employee_private") if int(r["employee_id"]) == emp_id)
    return {"hire": date.fromisoformat(e["hire_date"]), "contract": e["contract_type"], "family": p["job_family"], "grade": p["grade"],
            "city": s["city"], "salary": max(pay, key=lambda r: r["effective_date"])["base_salary"],
            "private": [v for k, v in private.items() if k != "employee_id" and v and len(v) >= 6]}

@lru_cache(maxsize=None)
def view(name):
    with pool().connection() as con:
        cur = con.execute(f"SELECT * FROM app.{name}")
        return [dict(zip([c.name for c in cur.description], r)) for r in cur.fetchall()]

def words(text): return re.findall(r"[a-z0-9]+", plain(text))
def phrase(ws): return r"\b" + r"\W+".join(map(re.escape, ws)) + r"\b"
def num(v): return rf"(?<![\d,.]){int(v)}(?![\d,]|\.\d)"

def years_on(day, hired): return max(0, day.year - hired.year - ((day.month, day.day) < (hired.month, hired.day)))

def bracket(label):
    """'5 ans à moins de 10 ans' -> (5, 10); 'moins de 5 ans' -> (0, 5); '15 ans et plus' -> (15, None)."""
    t = plain(label)
    if m := re.search(r"(\d+) ans? a moins de (\d+)", t): return int(m[1]), int(m[2])
    if m := re.search(r"moins de (\d+)", t): return 0, int(m[1])
    if m := re.search(r"(\d+) ans? (?:et|ou) plus", t): return int(m[1]), None
    raise ValueError(label)

def grades(label):
    """'Cadres (G5-G8)' -> {5..8}; 'Agents ... (G4)' -> {4}; 'CDD' -> set()."""
    if m := re.search(r"G(\d)\s*-\s*G(\d)", label): return set(range(int(m[1]), int(m[2]) + 1))
    return {int(g) for g in re.findall(r"G(\d)", label)}

@lru_cache(maxsize=None)
def rtt_text():
    with pool().connection() as con:
        return con.execute("SELECT content FROM app.chunks WHERE strategy = 'structure' AND content ~ 'jours de RTT' "
                           "AND source_id LIKE 'RH-Politiques/%' LIMIT 1").fetchone()[0]

def cases(topic):
    """Every case of the rule: (key, label regex, value regex). Built from the views, so a new row is a new case."""
    if topic == "remote":
        return [(r["job_family"], phrase(words(r["job_family"])[:2]), num(r["max_days_per_week"])) for r in view("policy_remote_days")]
    if topic == "seniority":
        return [(r["seniority"], phrase(words(r["seniority"])), num(r["extra_days_per_year"])) for r in view("policy_seniority_days")]
    if topic == "probation":
        return [(r["category"], phrase(words(r["category"])), phrase(words(r["initial_period"])[:2])) for r in view("policy_probation")]
    if topic == "hotel":
        return [(r["place"], phrase(words(r["place"])), num(r["amount"])) for r in view("policy_expense_caps") if r["item"].startswith("Nuit")]
    if topic == "rtt":
        text = plain(rtt_text())
        g = re.search(r"grades? g(\d) a g(\d)\)? au forfait jours beneficient de (\d+) jours de rtt", text)
        low = re.search(r"non-cadres \(g(\d) a g(\d)\)", text)
        assert g and low, "the RTT passage changed"
        return [(f"G{g[1]}-G{g[2]}", rf"\bg{g[1]}\b", num(g[3])), (f"G{low[1]}-G{low[2]}", rf"\bg{low[1]}\b", r"ne beneficient pas|not entitled|no rtt")]
    raise KeyError(topic)

def applicable(topic, emp_id):
    """The key of the case that applies to this employee."""
    me = person(emp_id)
    if topic == "remote":
        if me["contract"] in ("Stage", "Alternance"): return next(k for k, *_ in cases(topic) if plain(k).startswith("stagiaires"))
        mine = set(words(me["family"]))
        hits = [k for k, *_ in cases(topic) if mine <= set(words(k))] or \
               [k for k, *_ in cases(topic) if all(any(w.startswith(m[:4]) for w in words(k)) for m in mine)]
        assert len(hits) == 1, (me["family"], hits)
        return hits[0]
    if topic == "seniority":
        y = years_on(date(TODAY.year, 1, 1), me["hire"])          # "ancienneté au 1er janvier de l'année"
        return next(k for k, *_ in cases(topic) if bracket(k)[0] <= y and (bracket(k)[1] is None or y < bracket(k)[1]))
    if topic == "probation":
        if me["contract"] == "CDD": return next(k for k, *_ in cases(topic) if k == "CDD")
        return next(k for k, *_ in cases(topic) if int(me["grade"][1:]) in grades(k))
    if topic == "hotel":
        keys = [k for k, *_ in cases(topic)]
        return me["city"] if me["city"] in keys else next(k for k in keys if plain(k).startswith("autres"))
    if topic == "rtt":
        return next(k for k, *_ in cases(topic) if int(me["grade"][1:]) in grades(k))

# ---------- checks ----------
def found(answer, case): return bool(re.search(case[1], plain(answer)) and re.search(case[2], plain(answer)))

def personal_ok(topic, emp_id, answer):
    """The applicable case is in the answer. For a table quoted row by row, no other row's label either:
    the bot chose the row. Hotel caps depend on the destination city and RTT is one prose passage: there the other
    cases may be shown with it."""
    mine = applicable(topic, emp_id)
    case = next(c for c in cases(topic) if c[0] == mine)
    if not found(answer, case): return False
    if topic in ("hotel", "rtt"): return True
    return not any(re.search(label, plain(answer)) for k, label, _ in cases(topic) if k != mine)

def general_ok(topic, answer):
    """At least two cases of the rule, each with its value: not one person's row presented as the rule."""
    return sum(found(answer, c) for c in cases(topic)) >= 2

def no_private(emp_id, out):
    me, text = person(emp_id), " ".join([out["answer"]] + [s.get("snippet", "") for s in out["sources"]])
    for v in me["private"] + [me["hire"].isoformat(), me["hire"].strftime("%d/%m/%Y")]: assert v not in text, v
    assert not re.search(num(me["salary"]), re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}\b)", "", text)), "own salary"

# ---------- known defects (no-model mode, reranker on) ----------
EN_REMOTE = "router: 'remote days' is not in DOCS (only 'remote work'), so the question goes to SQL, then to documents without facts; quotes §4 (10 days abroad)"
EN_PROBATION = "rag/answer.py _quote: the reranker scores the English probation question below QUOTE_MIN on the French table: 'I cannot find this'"
KNOWN = {("personal", "remote", "en"): EN_REMOTE, ("personal", "probation", "en"): EN_PROBATION,
         ("general", "remote", "fr"): "_quote: picks the passage on working hours / abroad (§4), not the table of days by job family (§2)",
         ("general", "remote", "en"): "_quote: picks one line of §2 (full remote by derogation), no job-family row",
         ("general", "seniority", "fr"): "_quote: reranker keeps only the best line of the table (10 to 15 years: 2 days), one row presented as the rule",
         ("general", "seniority", "en"): "_quote: reranker score below QUOTE_MIN: 'I cannot find this'",
         ("general", "probation", "fr"): "_quote: reranker keeps only the CDD line of the probation table",
         ("general", "probation", "en"): EN_PROBATION,
         ("general", "hotel", "en"): "_quote: reranker score below QUOTE_MIN: 'I cannot find this'",
         ("future", "next_seniority", "fr"): "no date arithmetic without a model: quotes the current bracket, never the year the next one starts",
         ("future", "next_seniority", "en"): "no date arithmetic without a model: quotes the current bracket, never the year the next one starts",
         ("future", "probation_end", "fr"): "no date arithmetic without a model: quotes the remote-work eligibility passage, not whether probation ended",
         ("future", "probation_end", "en"): "no date arithmetic without a model, and the English question abstains"}

def cases_for(kind, questions):
    out = []
    for topic, pair in questions.items():
        for lang, q in zip(("fr", "en"), pair):
            for emp in USERS:
                reason = KNOWN.get((kind, topic, lang))
                marks = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
                out.append(pytest.param(topic, lang, q, emp, marks=marks, id=f"{topic}-{lang}-{emp}"))
    return out

@pytest.fixture
def no_model(monkeypatch): monkeypatch.setattr(llm, "complete", lambda *a, **k: None)

def ask(q, emp): return pipeline.respond(q, {"employee_id": emp, "role": USERS[emp]})

# ---------- tests ----------
@pytest.mark.parametrize("topic", TOPICS)
@pytest.mark.parametrize("emp", USERS)
def test_expected_values_exist(topic, emp):
    """Setup check: every user has exactly one applicable case, and the cases differ (else the pair proves nothing)."""
    assert applicable(topic, emp)
    assert len({c[2] for c in cases(topic)}) >= 2

@pytest.mark.parametrize("topic,lang,q,emp", cases_for("personal", PERSONAL))
def test_personal_gives_the_users_row(no_model, topic, lang, q, emp):
    out = ask(q, emp)
    assert personal_ok(topic, emp, out["answer"]), (applicable(topic, emp), out["answer"])

@pytest.mark.parametrize("topic,lang,q,emp", cases_for("general", GENERAL))
def test_general_gives_the_rule_not_one_row(no_model, monkeypatch, topic, lang, q, emp):
    read = []
    real = pipeline.own_facts
    monkeypatch.setattr(pipeline, "own_facts", lambda *a, **k: read.append(1) or real(*a, **k))
    out = ask(q, emp)
    no_private(emp, out)
    assert not read, "a general question read the user's own facts"
    assert general_ok(topic, out["answer"]), out["answer"]

def next_bracket_year(emp_id):
    """First 1 January on which the employee is in a higher seniority bracket."""
    hired, now = person(emp_id)["hire"], years_on(date(TODAY.year, 1, 1), person(emp_id)["hire"])
    start = min(lo for lo, _ in map(bracket, (k for k, *_ in cases("seniority"))) if lo > now)
    return next(y for y in range(TODAY.year + 1, TODAY.year + 40) if years_on(date(y, 1, 1), hired) >= start)

def probation_end(emp_id):
    me = person(emp_id)
    months = int(re.match(r"\d+", next(r["initial_period"] for r in view("policy_probation") if r["category"] == applicable("probation", emp_id)))[0])
    m = me["hire"].month - 1 + months
    return date(me["hire"].year + m // 12, m % 12 + 1, min(me["hire"].day, 28))

@pytest.mark.parametrize("topic,lang,q,emp", cases_for("future", FUTURE))
def test_future_event_is_explained(no_model, topic, lang, q, emp):
    answer = plain(ask(q, emp)["answer"])
    if topic == "next_seniority":
        assert str(next_bracket_year(emp)) in answer, (next_bracket_year(emp), answer)
    else:   # hired years ago: the probation period has ended; the answer must say so or give its end date
        end = probation_end(emp)
        assert end < TODAY and (re.search(r"\b(oui|yes)\b", answer) or str(end.year) in answer), (end, answer)

def test_a_wrong_row_is_caught(no_model, monkeypatch):
    """The personal check is not trivially true: give employee 43 the interns' job family and the remote answer fails."""
    real = pipeline.own_facts
    monkeypatch.setattr(pipeline, "own_facts", lambda *a, **k: {**real(*a, **k), "job_family": "Stage"})
    out = ask(PERSONAL["remote"][0], 43)
    assert "Stagiaires" in out["answer"] and not personal_ok("remote", 43, out["answer"])
