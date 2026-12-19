"""Question -> SQL -> checked -> run with the user's rights -> sentence.

Privacy: the model receives the question, the schema, the rules and example queries. It never receives database
values or the employee id. It writes a sentence with a {value} slot, and the values are inserted here.
"""
import json, logging, os, re
from functools import lru_cache
from pathlib import Path
import psycopg
import sqlglot
from sqlglot import exp
from rapidfuzz import fuzz, process, utils
from api import llm
from api.database import run_checked
from guardrails.input import plain
from nl2sql import retrieval, rules
from nl2sql.validator import SCHEMA, Rejected

SEED = Path(__file__).resolve().parents[2] / "data" / "nl2sql_seed"
MAX_CORRECTIONS = 2
TEXT = {
    "refused": {"fr": "Je ne peux pas communiquer ces informations : elles concernent d'autres personnes et votre profil n'y donne pas accès.",
                "en": "I cannot share this information: it concerns other people and your role does not give access to it."},
    "small": {"fr": "Je ne peux pas donner cette statistique : elle porte sur moins de 5 personnes ou sur des données auxquelles votre profil n'a pas accès.",
              "en": "I cannot share this statistic: it covers fewer than 5 people, or data your role cannot access."},
    "empty": {"fr": "Aucun résultat ne correspond à votre demande.", "en": "There is none: no record matches your request."},
    "no_site": {"fr": "MedNumTrust n'a pas de site à {} : il n'y a donc aucune donnée. Les sites sont : {}.", "en": "MedNumTrust has no site in {}, so there is no data. The sites are: {}."},
    "balance_today": {"fr": "Attention : les soldes enregistrés sont ceux d'aujourd'hui, pas ceux de la date demandée.", "en": "Note: the recorded balances are today's, not those of the date you asked about."},
    "hidden": {"fr": "Les groupes de moins de 5 personnes ne sont pas affichés.", "en": "Groups of fewer than 5 people are not shown."}}

PROMPT = """You turn HR questions into one PostgreSQL SELECT. Reply with JSON only:
{{"sql": "...", "answer": "..."}}  or  {{"sql": null}} if the tables cannot answer the question.
sql: return only the columns asked for, never ids unless asked. For people, return first_name and last_name. Use ROUND(x, 1) for averages and rates.
answer: one sentence in {language}. If the result is a single row, write {{column_alias}} where each value goes. If it can have several rows, write only an introduction ending with a colon. Never guess a value.
Write :me for the signed-in employee's employee_id ("I", "my", "mon", "mes"). "My team" = employees.manager_id = :me. Never invent an id.
Today is 2026-12-01. Subtracting two dates gives days.
Codes: leave_type_code CP (congés payés), RTT, MAL (maladie), MAT, PAT, SS, FAM; leave status approved, pending, rejected, cancelled; enrollment status completed, enrolled, cancelled, no_show; posting status open, filled, cancelled; contract_type CDI, CDD, Stage, Alternance; work_mode onsite, hybrid, remote.
trainings.mandatory and job_positions.is_manager are integers: write mandatory = 1, never a bare condition.
"congés", "vacation" or "paid leave" alone means leave_type_code = 'CP'. Never add or average different leave types together unless asked.
current_salaries already holds the current salary of each employee (rule R4).
Tables:
{schema}
Joins: same column name; departments.head_employee_id, employees.manager_id = employees.employee_id.
Rules:
{rules}"""

PERIOD = r"semaine|week|absent|absence|\boff\b|on leave|en cong|trimestre|quarter|semestre|half[- ]year|(dernier|prochain|last|next|this|ce) (mois|month)|mois (dernier|prochain|pass)|lundi|mardi|mercredi|jeudi|vendredi|(mon|tues|wednes|thurs|fri)day"
PERIOD_HELP = """
Today is a Tuesday. Weeks run from Monday to Sunday: this week is 2026-11-30 to 2026-12-06, next week is 2026-12-07 to 2026-12-13.
This month is December 2026, last month November 2026, next month January 2027.
This quarter is 2026-10-01 to 2026-12-31, last quarter 2026-07-01 to 2026-09-30. Last half-year: 2026-01-01 to 2026-06-30.
Someone is absent during a period when the leave overlaps it: start_date <= end of the period AND end_date >= start of the period, with status approved."""

@lru_cache(maxsize=None)
def examples():
    return [json.loads(l) for l in open(SEED / "examples.jsonl", encoding="utf-8") if l.strip()]

@lru_cache(maxsize=None)
def _context():
    rules = (SEED / "business_rules.md").read_text(encoding="utf-8").split("## Definitions")[1].split("## Access-control")[0]
    return "\n".join(f"{t}({', '.join(c)})" for t, c in SCHEMA.items()), rules.replace("**", "").strip()

@lru_cache(maxsize=None)
def directory():
    """(id, "first last", "last first", code) of every employee. The directory is visible to everyone."""
    _, r = run_checked("SELECT employee_id, first_name, last_name, employee_code FROM employees ORDER BY employee_id", {"employee_id": 0, "role": "employee"})
    return tuple((i, plain(f"{f} {l}"), plain(f"{l} {f}"), plain(c)) for i, f, l, c in r["rows"])

def similar(question, k=3):
    """Nearest examples by words: the no-model fallback, and what SQL_RETRIEVAL=words uses."""
    hits = process.extract(question, [e["question"] for e in examples()], scorer=fuzz.token_sort_ratio,
                           processor=utils.default_process, limit=k)
    return [(examples()[i], score) for _, score, i in hits]

def retrieve(question):
    """(level, examples, tables, notes) for the prompt. Close example: example-driven. Otherwise documentation-driven: column notes are added."""
    if os.getenv("SQL_RETRIEVAL", "datrics") != "words":
        try:
            names = [n[1:] for n in directory()]
            level, found, _ = retrieval.find_examples(question, names)
            tables = retrieval.find_tables(question, names, found)
            return level, found, tables, retrieval.table_notes(tables) if level in ("expanded", "none") else ""
        except Exception as e:                  # never lose an answer because the search model is missing
            logging.getLogger("retrieval").warning("word matching used instead (%s)", type(e).__name__)
    return "words", [e for e, _ in similar(question)], [], ""

EVENTS = r"(embauche|recrut|arrivee|entree|joined|hire|joiner|arriv).*(depart|sorti|quitt|left|leaver|leaving)|(depart|sorti|quitt|left|leaver).*(embauche|recrut|arrivee|entree|joined|hire|joiner|arriv)"
EVENTS_HELP = """
Two kinds of events are counted: give each its own condition, COUNT(CASE WHEN hire_date is in the period THEN 1 END) and COUNT(CASE WHEN termination_date is in the period THEN 1 END). Never use COUNT(termination_date) alone: it ignores the period."""

TRAINING = r"(formations?|trainings?|courses?).{0,40}(obligatoire|mandatory|required|compulsory)|(obligatoire|mandatory|required|compulsory).{0,40}(formations?|trainings?|courses?)"
TRAINING_HELP = """
An employee e has finished their mandatory training when all of them are completed. Use exactly this condition, with the date limit only if one is given:
(SELECT COUNT(DISTINCT te.training_id) FROM training_enrollments te JOIN trainings t ON t.training_id = te.training_id WHERE te.employee_id = e.employee_id AND t.mandatory = 1 AND te.status = 'completed' AND te.session_date <= DATE '...') = (SELECT COUNT(*) FROM trainings WHERE mandatory = 1)
Employees active at a past date: hire_date <= date AND (termination_date IS NULL OR termination_date > date), all contract types."""
PLACES = "|".join([*rules.SITES.values(), *rules.DEPARTMENTS.values(), r"service client|customer service"])      # only when one is named
PLACES_HELP = """
To keep one site, filter on sites.city (Paris, Lyon, Tunis); to show a site, use sites.name.
To show a department, use departments.name; to keep one, filter on departments.code: DG direction générale, RH human resources, FIN finance, ENG software engineering / IT, DATA data and AI, SEC security and compliance, PROD product, SALES sales / commercial, SUP customer support / service client, LEG legal."""

def _messages(question, lang, knowledge, trace=None):
    schema, rules = _context()
    system = PROMPT.format(language="English" if lang == "en" else "French", schema=schema, rules=rules)
    if re.search(PERIOD, question, re.I): system += PERIOD_HELP
    if re.search(EVENTS, plain(question)): system += EVENTS_HELP
    if re.search(TRAINING, plain(question)): system += TRAINING_HELP
    if re.search(PLACES, plain(question)): system += PLACES_HELP
    if knowledge: system += "\nCompany terms:\n" + "\n".join(f"- {k}" for k in knowledge)
    level, found, tables, notes = retrieve(question)
    if trace is not None: trace.update({"level": level, "tables": tables})
    if notes: system += "\nNotes on the columns most likely needed:\n" + notes
    shots = "\n".join(f"Q: {e['question']}\nSQL: {e['sql']}" for e in found)
    return [{"role": "system", "content": system}, {"role": "user", "content": f"Similar examples:\n{shots}\n\nQuestion: {question}"}]

def _draft(messages):
    out = llm.complete(messages, json=True, max_tokens=1500)
    if out is None: return None, None
    try:
        data = json.loads(re.sub(r"^```(?:json)?|```$", "", out["text"].strip()).strip())
        return (data if isinstance(data, dict) else {"error": "Reply with a JSON object."}), out
    except ValueError:
        return {"error": "Reply with valid JSON."}, out

def answer_sql(question, user, lang="fr", knowledge=()):
    """Returns {answer, sql, sql_result, refused, trace}. answer is None when this path cannot answer."""
    trace = {"mode": "model", "attempts": 0, "tokens_in": 0, "tokens_out": 0, "models": [], "errors": []}
    messages = _messages(question, lang, knowledge, trace)
    for _ in range(1 + MAX_CORRECTIONS):
        draft, call = _draft(messages)
        if draft is None: break
        trace["attempts"] += 1
        trace["tokens_in"] += call["tokens_in"]; trace["tokens_out"] += call["tokens_out"]; trace["models"].append(call["model"])
        trace["cached"] = trace.get("cached", 0) + bool(call.get("cached"))
        sql = draft.get("sql")
        if not sql and "error" not in draft: return _result(None, trace=trace)
        try:
            if not isinstance(sql, str): raise Rejected(draft.get("error", "sql must be a string."))
            checked, result = run_checked(sql, user)
            return _finish(checked, result, str(draft.get("answer") or ""), lang, user, trace, question)
        except (Rejected, psycopg.Error) as e:
            problem = str(e).split("\n")[0][:300]
            trace["errors"].append(problem)
            messages = messages[:2] + [{"role": "assistant", "content": call["text"][:3000]},
                                       {"role": "user", "content": f"This failed: {problem}\nReturn the corrected JSON."}]
    # No model, or no valid query: first the questions our own rules fully understand (nl2sql/rules.py).
    built = rules.build(question, lang, knowledge, directory())
    if built:
        trace["mode"] = "rules"
        try:
            checked, result = run_checked(built[0], user)
            return _finish(checked, result, built[1], lang, user, trace, question)
        except (Rejected, psycopg.Error) as e:
            trace["errors"].append(str(e).split("\n")[0][:300])
    # Then only reuse an example that asks the same question.
    trace["mode"] = "example"
    example, score = similar(question, 1)[0]
    if score >= 92:
        try:
            checked, result = run_checked(example["sql"], user)
            return _finish(checked, result, "", lang, user, trace, question)
        except (Rejected, psycopg.Error) as e:
            trace["errors"].append(str(e).split("\n")[0][:300])
    return _result(None, trace=trace)

def _result(answer, sql=None, sql_result=None, refused=False, trace=None):
    return {"answer": answer, "sql": sql, "sql_result": sql_result, "refused": refused, "trace": trace}

def _names_a_report(question, user):
    """True when everyone named in the question works, directly or not, for this manager."""
    text = plain(question)
    named = {i for i, *names in directory() if any(re.search(rf"\b{re.escape(n)}\b", text) for n in names)} - {user["employee_id"]}
    _, r = run_checked("SELECT employee_id, manager_id FROM employees ORDER BY employee_id", {"employee_id": 0, "role": "employee"})
    boss = dict(r["rows"])
    def works_for(i, seen=()):
        return i is not None and i not in seen and (boss.get(i) == user["employee_id"] or works_for(boss.get(i), (*seen, i)))
    return bool(named) and all(works_for(i) for i in named)

def _unknown_city(sql):
    """A place in the filter where the company has no site: say so, rather than "0" or "no result"."""
    _, r = run_checked("SELECT city FROM sites ORDER BY site_id", {"employee_id": 0, "role": "employee"})
    cities = [c for c, in r["rows"]]; known = {plain(c) for c in cities}
    tree = sqlglot.parse_one(sql, dialect="postgres")
    for e in tree.find_all(exp.EQ, exp.In, exp.ILike, exp.Like):
        if isinstance(e.this, exp.Column) and e.this.name == "city" or any(isinstance(c, exp.Column) and c.name == "city" for c in e.this.find_all(exp.Column)):
            for v in e.find_all(exp.Literal):
                if v.is_string and not any(k in plain(v.name) for k in known): return v.name.strip("%"), cities
    return None

def _past_balance(sql, question):
    """leave_balances holds one line per year, as it stands today. A balance "on 30 June" is not recorded."""
    return "leave_balances" in sql and bool(re.search(rf"\b(au|le|on|at|as of|fin|end of) (the )?(\d{{1,2}}(er|st|nd|rd|th)? )?({rules.MONTH})\b", plain(question)))

def _finish(checked, result, template, lang, user, trace, question=""):
    rows = result["rows"]
    place = _unknown_city(checked.sql)
    if place:
        return _result(TEXT["no_site"][lang].format(place[0], ", ".join(place[1])), checked.sql, result, trace=trace)
    blank = not rows or all(v is None for r in rows for v in r)
    if checked.aggregate and blank:
        return _result(TEXT["small"][lang], refused=True, trace=trace)
    if checked.limited and blank and user["role"] == "manager" and "salar" not in checked.sql and _names_a_report(question, user):
        return _result(TEXT["empty"][lang], checked.sql, result, trace=trace)      # allowed to see it, but nothing is recorded
    if checked.limited and (user["role"] == "employee" or blank or "COUNT(" in checked.sql.upper()):
        return _result(TEXT["refused"][lang], refused=True, trace=trace)
    text = TEXT["empty"][lang] if blank else write(result, template, lang)
    if not blank and _past_balance(checked.sql, question): text += " " + TEXT["balance_today"][lang]
    if checked.aggregate and len(rows) > 1: text += " " + TEXT["hidden"][lang]
    return _result(text, checked.sql, result, trace=trace)

def show(value, lang):
    if value is None: return "-"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", str(value))
        return f"{m[3]}/{m[2]}/{m[1]}" if m and lang == "fr" else str(value)
    text = f"{value:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else f"{value:,}"
    if isinstance(value, int) and 1900 <= value <= 2100: return str(value)
    return text.replace(",", " ").replace(".", ",") if lang == "fr" else text

FRENCH = {"hires": "embauches", "joined": "arrivées", "departures": "départs", "left": "départs", "count": "nombre", "total": "total", "average": "moyenne",
          "headcount": "effectif", "remaining": "restant", "days": "jours", "salary": "salaire", "rate": "taux", "year": "année", "month": "mois"}

def label(column, lang):
    words = column.replace("_", " ")
    return " ".join(FRENCH.get(w, w) for w in words.split()) if lang == "fr" else words

def write(result, template, lang):
    columns, rows = result["columns"], result["rows"]
    template = re.sub(r"\s+", " ", template).strip()
    if len(rows) == 1:
        values = {c: show(v, lang) for c, v in zip(columns, rows[0])}
        slots = re.findall(r"\{(\w+)\}", template)
        if len(columns) == 1 and len(slots) == 1: values[slots[0]] = values[columns[0]]
        # Every value must appear, through a slot only: a number written by the model itself is not trusted.
        if slots and set(slots) <= values.keys() and set(columns) <= set(slots) | ({columns[0]} if len(columns) == 1 else set()):
            return re.sub(r"\{(\w+)\}", lambda m: values[m[1]], template)
        if not (template.endswith(":") and not slots and len(columns) > 1):
            return ("Résultat : " if lang == "fr" else "Result: ") + ", ".join(values.values()) + "."
    intro = template if template.endswith(":") and "{" not in template else ("Voici le résultat :" if lang == "fr" else "Here is the result:")
    numeric = [any(isinstance(r[i], (int, float)) for r in rows) for i in range(len(columns))]
    lines = []
    for r in rows:
        words = " ".join(show(v, lang) for v, n in zip(r, numeric) if not n)
        several = sum(numeric) > 1                 # "joined 4, left 0" rather than "4, 0"
        numbers = ", ".join((label(c, lang) + " " if several else "") + show(v, lang) for c, v, n in zip(columns, r, numeric) if n)
        lines.append("- " + " : ".join(x for x in (words, numbers) if x))
    return intro + "\n" + "\n".join(lines)
