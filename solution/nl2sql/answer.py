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
ABOUT_AGE = r"\b(age|ages|aged|old|older|oldest|young\w*|jeunes?|vieux|vieil\w*|naissance|nee?s?|birth\w*|born|anniversaires?|retraites?|retire\w*)\b"
TEXT = {
    "refused": {"fr": "Je ne peux pas communiquer ces informations : elles concernent d'autres personnes et votre profil n'y donne pas accès.",
                "en": "I cannot share this information: it concerns other people and your role does not give access to it."},
    "small": {"fr": "Je ne peux pas donner cette statistique : elle porte sur moins de 5 personnes ou sur des données auxquelles votre profil n'a pas accès.",
              "en": "I cannot share this statistic: it covers fewer than 5 people, or data your role cannot access."},
    "team": {"fr": "Je ne peux vous donner que les statistiques salariales de votre équipe, pas celles de l'entreprise ou d'un autre périmètre.",
             "en": "I can only give you salary statistics for your own team, not for the company or another group."},
    "precise": {"fr": "Je ne peux pas donner cette statistique : ce filtre est si précis qu'il permettrait de retrouver la valeur d'une personne. Essayez par année entière ou par département.",
                "en": "I cannot share this statistic: the filter is so precise that it could reveal one person's value. Try whole years, or a department."},
    "no_team": {"fr": "Aucune personne ne vous est rattachée directement : il n'y a donc pas de données d'équipe.", "en": "Nobody reports directly to you, so there is no team data."},
    "empty": {"fr": "Aucun résultat ne correspond à votre demande.", "en": "There is none: no record matches your request."},
    "no_site": {"fr": "MedNumTrust n'a pas de site à {} : il n'y a donc aucune donnée. Les sites sont : {}.", "en": "MedNumTrust has no site in {}, so there is no data. The sites are: {}."},
    "no_site_there": {"fr": "MedNumTrust n'a pas de site pour « {} ». Les sites sont : {}.", "en": "MedNumTrust has no site for \"{}\". The sites are: {}."},
    "balance_today": {"fr": "Attention : les soldes enregistrés sont ceux d'aujourd'hui, pas ceux de la date demandée.", "en": "Note: the recorded balances are today's, not those of the date you asked about."},
    "reviews": {"fr": "Aucune évaluation ne correspond. Les évaluations enregistrées portent sur les années {}, sans date précise.", "en": "No review matches. The recorded reviews cover the years {}, without an exact date."},
    "hidden": {"fr": "Les groupes de moins de 5 personnes ne sont pas affichés.", "en": "Groups of fewer than 5 people are not shown."}}

PROMPT = """You turn HR questions into one PostgreSQL SELECT. Reply with JSON only:
{{"sql": "...", "answer": "..."}}  or  {{"sql": null}} if the tables cannot answer the question.
sql: return only the columns asked for, never ids unless asked. For people, return first_name and last_name. Use ROUND(x, 1) for averages and rates.
answer: one sentence in {language}. If the result is a single row, write {{column_alias}} where each value goes. If it can have several rows, write only an introduction ending with a colon. Never guess a value.
Write :me for the signed-in employee's employee_id ("I", "my", "mon", "mes"). "My team" = employees.manager_id = :me. Never invent an id.
Today is 2026-12-01. Subtracting two dates gives days.
Codes: leave_type_code CP (congés payés), RTT, MAL (maladie), MAT, PAT, SS, FAM; leave status approved, pending, rejected, cancelled; enrollment status completed, enrolled, cancelled, no_show; posting status open, filled, cancelled; contract_type CDI, CDD, Stage, Alternance; work_mode onsite, hybrid, remote.
fte = 1 is full time ("temps plein", "full-time"), below 1 part time.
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
This quarter is 2026-10-01 to 2026-12-31. Last quarter ("le dernier trimestre", "le trimestre dernier") is the previous, finished one: 2026-07-01 to 2026-09-30. Last half-year: 2026-01-01 to 2026-06-30.
In any year: first half = 01-01 to 06-30, second half = 07-01 to 12-31; Q1 = 01-01 to 03-31, Q2 = 04-01 to 06-30, Q3 = 07-01 to 09-30, Q4 = 10-01 to 12-31.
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
"""
# A number of people at a past date, or a rate: the usual mistakes are counting today's staff and filtering the denominator.
_WHEN, _STAFF = rf"({rules.MONTH}|20\d\d|trimestre|quarter|semestre|half)", r"\b(actifs?|actives?|effectifs?|headcount|anciennete|seniority|turnover|rotation)\b"
STAFF = rf"{_STAFF}.*{_WHEN}|{_WHEN}.*{_STAFF}"
STAFF_HELP = """
A date in the question ("at 30 June", "by June 30") applies to the staff too. Employees active at that date: hire_date <= date AND (termination_date IS NULL OR termination_date > date), all contract types (no filter on contract_type unless asked). Never use termination_date IS NULL alone with a past date.
Average headcount of a period: the mean of the headcount at its first and last day. Headcount counts people, not fte.
For a rate per group, count each part with its own CASE, for example ROUND(100.0 * COUNT(CASE WHEN <event> THEN 1 END) / NULLIF(COUNT(CASE WHEN <in the reference headcount> THEN 1 END), 0), 1), and do not filter on the event in WHERE: that would remove people from the headcount. Return the count, the headcount and the rate.
For two figures per group from different tables, compute each in its own WITH block, then join them; never use an outer column in a subquery after GROUP BY. For "my team", every block has manager_id = :me.
"How many" wants a count, not names.
Seniority is in years: (date - hire_date) / 365.25."""
BALANCE = r"\bsoldes?\b|\brest(e|ent|ant|ants|antes?)\b|balance|remaining|\bleft\b"      # only today's balances are recorded, so today's staff
DAILY = r"(chaque|par) jour|jour par jour|(each|every|per|by) day|day by day|daily|quel jour|which day|le jour ou"
DAILY_HELP = """
One row per day: list the days yourself and count inside, so that days with nobody appear too. generate_series is not allowed. Form:
SELECT d.day, (SELECT COUNT(DISTINCT l.employee_id) FROM leave_requests l JOIN employees e ON e.employee_id = l.employee_id WHERE <who> AND l.status = 'approved' AND l.start_date <= d.day AND l.end_date >= d.day) AS on_leave FROM (VALUES (DATE '...'), (DATE '...')) AS d(day) ORDER BY d.day"""
COMPARE = r"more or (fewer|less)|compare|\bdifference|\becart|evolution|how did .* change"
COMPARE_HELP = """
For a difference, the sentence says "a difference of {column_alias}" ("un écart de"), never "more or fewer"."""
# Read on the original text: a capital letter after "à" or "in" that is not a month. Examples, names and departments do no harm here.
COUNTRY = r"\b(france|francais|french|tunisie|tunisia|allemagne|germany|espagne|spain|belgique|belgium|suisse|switzerland|maroc|morocco|italie|italy|royaume-uni|uk|pays|countr(y|ies))\b"
CITY = r"(?:\bà|\bin|\bat) (?!(?:January|February|March|April|May|June|July|August|September|October|November|December|Q\d)\b)[A-Z]\w+"
CITY_HELP = """
The only sites are in Paris, Lyon and Tunis. If another city is named, still write the query with sites.city = 'that city': the program explains that there is no site there."""
COUNTRY_HELP = """
sites.country holds only 'FR' (Paris, Lyon) and 'TN' (Tunis), never a country name. If another country is named, still write the query with its two-letter code in the list: the program explains that there is no site there."""
ABSENCES = r"\babsences?\b|\babsenteeism|\babsenteisme"
ABSENCES_HELP = """
"absences" alone means every leave type, approved requests only: status = 'approved' and no filter on leave_type_code. If it is not clear whether days or requests are wanted, return both SUM(working_days) and COUNT(*)."""
PLACES = "|".join([*rules.SITES.values(), *rules.DEPARTMENTS.values(), r"service client|customer service"])      # only when one is named
PLACES_HELP = """
To keep one site, filter on sites.city (Paris, Lyon, Tunis); to show a site, use sites.name.
To show a department, use departments.name; to keep one, filter on departments.code: DG direction générale, RH human resources, FIN finance, ENG software engineering / IT, DATA data and AI, SEC security and compliance, PROD product, SALES sales / commercial, SUP customer support / service client, LEG legal."""

ABSENT = r"\babsente?s?\b|\boff (work|sick)?\b|\baway\b|\bout of (the )?office\b"
ARE_WE_OFF = r"\b(we|i)( \w+)? off\b"       # "are we off at Christmas?" asks for a rule, not for who is absent (E56)
ABSENT_HELP = """
"absent", "away" or "off" means any kind of leave: no filter on leave_type_code, even when "congés" or "leave" also appears. Use approved requests, and pending ones only if the question says so. For names, use SELECT DISTINCT."""

ONE_KIND = r"maladie|sick|\bcp\b|\brtt\b|payes?\b|paid|maternite|paternite|maternity|paternity|sans solde|unpaid|famil"
def _absent_one_kind(sql, question):
    """"Who is absent?" counts every kind of leave; models often keep paid leave only because "congés" is in the question."""
    text = plain(question)
    return bool(re.search(ABSENT, text) and not re.search(ONE_KIND, text) and re.search(r"(?i)leave_type_code\s*(=|IN\b)", sql))

def _messages(question, lang, knowledge, trace=None):
    schema, rules = _context()
    system = PROMPT.format(language="English" if lang == "en" else "French", schema=schema, rules=rules)
    if re.search(PERIOD, question, re.I): system += PERIOD_HELP
    if re.search(EVENTS, plain(question)): system += EVENTS_HELP
    if re.search(TRAINING, plain(question)): system += TRAINING_HELP
    if (re.search(STAFF, plain(question)) or re.search(TRAINING, plain(question))) and not re.search(BALANCE, plain(question)): system += STAFF_HELP
    if re.search(DAILY, plain(question)): system += DAILY_HELP
    if re.search(COMPARE, plain(question)): system += COMPARE_HELP
    if re.search(CITY, question) or re.search(r"(?:[Ss]ites?|[Aa]gences?|[Oo]ffices?|celui|celle) (?:de |d'|in |of )[A-Z]", question): system += CITY_HELP
    if re.search(COUNTRY, plain(question)): system += COUNTRY_HELP
    if re.search(ABSENCES, plain(question)): system += ABSENCES_HELP
    if re.search(ABSENT, plain(question)) and not re.search(ONE_KIND + "|" + ARE_WE_OFF, plain(question)): system += ABSENT_HELP
    if re.search(PLACES, plain(question)): system += PLACES_HELP
    if knowledge: system += "\nCompany terms:\n" + "\n".join(f"- {k}" for k in knowledge)
    level, found, tables, notes = retrieve(question)
    if trace is not None: trace.update({"level": level, "tables": tables})
    if notes: system += "\nNotes on the columns most likely needed:\n" + notes
    shots = "\n".join(f"Q: {e['question']}\nSQL: {e['sql']}" for e in found)
    return [{"role": "system", "content": system}, {"role": "user", "content": f"Similar examples:\n{shots}\n\nQuestion: {question}"}]

def _problem(error):
    """What the model is told. A database message can quote a value ('invalid input syntax for integer: "..."'), so only
    errors about the query itself (SQLSTATE class 42: unknown column, syntax, types) keep their text."""
    if isinstance(error, Rejected): return str(error).split("\n")[0][:300]
    code = getattr(error, "sqlstate", None) or "unknown"
    if code.startswith("42"): return str(error).split("\n")[0][:300]
    return {"57014": "the query is too slow: make it simpler.", "22012": "division by zero: use NULLIF.",
            "21000": "a subquery returns several rows: use IN or an aggregate."}.get(code, f"the database refused the query (code {code}). Check types, casts and dates.")

def _draft(messages):
    out = llm.complete(messages, json=True, max_tokens=1500)
    if out is None: return None, None
    return llm.read_json(out["text"]) or {"error": "Reply with a JSON object."}, out

def answer_sql(question, user, lang="fr", knowledge=()):
    """Returns {answer, sql, sql_result, refused, trace}. answer is None when this path cannot answer."""
    trace = {"mode": "model", "attempts": 0, "tokens_in": 0, "tokens_out": 0, "models": [], "errors": []}
    messages = _messages(question, lang, knowledge, trace)
    for turn in range(1 + MAX_CORRECTIONS):
        draft, call = _draft(messages)
        if draft is None: break
        trace["attempts"] += 1
        trace["tokens_in"] += call["tokens_in"]; trace["tokens_out"] += call["tokens_out"]; trace["models"].append(call["model"])
        trace["cached"] = trace.get("cached", 0) + bool(call.get("cached"))
        sql = draft.get("sql")
        if not sql and "error" not in draft: return _result(None, trace=trace)
        try:
            if not isinstance(sql, str): raise Rejected(draft.get("error", "sql must be a string."))
            if turn < MAX_CORRECTIONS and re.search(r"(?i)country[^;]{0,40}'(france|tunisie|tunisia)'", sql): raise Rejected("sites.country holds only 'FR' and 'TN'.")
            if turn < MAX_CORRECTIONS and _absent_one_kind(sql, question):
                raise Rejected('"Absent" means every kind of leave here: remove the condition on leave_type_code and use SELECT DISTINCT.')
            if turn < MAX_CORRECTIONS and _todays_staff(sql, question):
                raise Rejected("The question gives a past date, but termination_date IS NULL alone selects today's staff. Use hire_date <= date AND (termination_date IS NULL OR termination_date > date) for the people.")
            checked, result = run_checked(sql, user)
            if turn < MAX_CORRECTIONS and checked.refuse == "team" and re.search(MY_TEAM, plain(question)):
                raise Rejected("The question is about my team: every SELECT that reads salaries must join employees and have manager_id = :me in its own WHERE.")
            if turn < MAX_CORRECTIONS and not result["rows"] and re.search(CODE_AS_NAME, sql):
                raise Rejected("departments.name holds full names such as 'Ingénierie Logicielle'. Compare the short code with departments.code.")
            if turn < MAX_CORRECTIONS and (checked.limited or checked.refuse or checked.aggregate) and user["role"] != "hr_admin" and public_grid(question):
                raise Rejected("The question is about the public pay grid: read only salary_grid(grade, min_salary, max_salary, status_label), not salaries or employees.")
            # A team query with one block open to everybody is refused later: ask for the condition instead of loosening the check.
            if turn < MAX_CORRECTIONS and checked.limited and user["role"] == "manager" and "salar" not in checked.sql and f"manager_id = {int(user['employee_id'])}" in checked.sql:
                raise Rejected("Every SELECT or WITH block that reads employees, leave, trainings or reviews must join employees and have manager_id = :me in its own WHERE.")
            # An HR administrator is limited only by birth_date. Listed but not needed, it would refuse a question they may ask.
            if turn < MAX_CORRECTIONS and checked.limited and user["role"] == "hr_admin" and not re.search(ABOUT_AGE, plain(question)):
                raise Rejected("birth_date is confidential and this question does not need it: remove it, and list only the columns the answer needs.")
            return _finish(checked, result, str(draft.get("answer") or ""), lang, user, trace, question)
        except (Rejected, psycopg.Error) as e:
            problem = _problem(e)
            logging.getLogger("sql").info("refused query: %s | %s", problem, sql)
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
            trace["errors"].append(_problem(e))
    # Then only reuse an example that asks the same question.
    trace["mode"] = "example"
    example, score = similar(question, 1)[0]
    if score >= 92:
        try:
            checked, result = run_checked(example["sql"], user)
            return _finish(checked, result, "", lang, user, trace, question)
        except (Rejected, psycopg.Error) as e:
            trace["errors"].append(_problem(e))
    return _result(None, trace=trace)

def public_grid(question):
    """The pay range of a grade is public. The average or the pay of real people is not."""
    text = plain(question)
    return bool(re.search(r"\b(grille|fourchettes?|bareme|salary (grid|range|band)s?|pay (grid|range|band|scale)s?|(range|band)s? (of|for)|(salaire|salary|pay) (minimum|maximum|mini|maxi|min|max)|(minimum|maximum) (salaire|salary|pay))\b", text)
                and re.search(r"\bgrades?\b|\bg ?[1-8]\b|salair|salar|\bpay\b|remuneration", text)
                and not re.search(r"moyen|average|\bmean\b|median|\breel|\bactual|collegue|colleague|equipe|team|qui (gagne|touche)|who (earns|gets)", text))

def pay_grid(question, user, lang, trace):
    """The public grid, read by a fixed query: used when the model keeps asking for real salaries."""
    grades = sorted({g.upper().replace(" ", "") for g in re.findall(r"\bg ?[1-8]\b", plain(question))})
    sql = "SELECT grade, min_salary, max_salary FROM salary_grid" + (f" WHERE grade IN ({', '.join(repr(g) for g in grades)})" if grades else "") + " ORDER BY grade"
    checked, result = run_checked(sql, user)
    intro = "Grille salariale publique, en € brut par an :" if lang == "fr" else "Public pay grid, in € gross per year:"
    to = "à" if lang == "fr" else "to"
    return _result(intro + "\n" + "\n".join(f"- {g} : {show(a, lang)} {to} {show(b, lang)}" for g, a, b in result["rows"]), checked.sql, result, trace=trace)

MY_TEAM = r"\b(mon|my) (equipe|team)\b|\bmes (n-1|subordonne|collaborat)|\bmy (direct )?reports\b"

def _no_team(sql, user):
    """A question about "my team" from somebody nobody reports to: say so, rather than "0" or "no result"."""
    if user["role"] == "employee" or f"manager_id = {int(user['employee_id'])}" not in sql: return False
    _, r = run_checked(f"SELECT COUNT(*) FROM employees WHERE manager_id = {int(user['employee_id'])} AND termination_date IS NULL", {"employee_id": 0, "role": "employee"})
    return r["rows"] == [[0]]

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

CODE_AS_NAME = r"(?i)\b(name|dept|department(_name)?)\s*(=|IN \()\s*'(DG|RH|FIN|ENG|DATA|SEC|PROD|SALES|SUP|LEG)'"

def place_without_site(question, lang):
    """"le site de Berlin", "en Allemagne": the sentence to give when nothing was found, or None."""
    _, r = run_checked("SELECT city FROM sites ORDER BY site_id", {"employee_id": 0, "role": "employee"})
    cities = [c for c, in r["rows"]]; known = {plain(c) for c in cities} | {"france", "tunisie", "tunisia", "medtech", "mednumtrust"}
    found = re.findall(r"(?:[Ss]ites?|[Bb]ureaux?|[Aa]gences?|[Oo]ffices?|[Cc]elui|[Cc]elle) (?:de |d'|in |of |à )([A-ZÉ][\w-]+)", question)
    found += [m for m in re.findall(r"\b[A-Z]\w+", question) if re.fullmatch(COUNTRY, plain(m)) and plain(m) not in ("francais", "french", "pays", "country", "countries")]
    unknown = [f for f in dict.fromkeys(found) if plain(f) not in known]
    return TEXT["no_site_there"][lang].format(unknown[0], ", ".join(cities)) if unknown else None

def _unknown_city(sql):
    """A place in the filter where the company has no site: say so, rather than "0" or "no result"."""
    countries = {"fr", "tn"}
    _, r = run_checked("SELECT city FROM sites ORDER BY site_id", {"employee_id": 0, "role": "employee"})
    cities = [c for c, in r["rows"]]; known = {plain(c) for c in cities}
    tree = sqlglot.parse_one(sql, dialect="postgres")
    for e in tree.find_all(exp.EQ, exp.In, exp.ILike, exp.Like):
        if any(c.name == "city" for c in e.this.find_all(exp.Column)):
            for v in e.find_all(exp.Literal):
                if v.is_string and not any(k in plain(v.name) for k in known): return v.name.strip("%"), cities
        if isinstance(e, (exp.EQ, exp.In)) and any(c.name == "country" for c in e.this.find_all(exp.Column)):
            for v in e.find_all(exp.Literal):
                if v.is_string and plain(v.name) not in countries: return v.name, cities
    return None

def _on_a_date(question):
    return bool(re.search(rf"\b(au|le|on|at|by|as of|fin|end of) (the )?(\d{{1,2}}(er|st|nd|rd|th)? )?({rules.MONTH})\b", plain(question)))

def _todays_staff(sql, question):
    """True when the question is about the staff at a past date and the query keeps only the people still here today."""
    text = plain(question)
    if not (_on_a_date(question) and (re.search(STAFF, text) or re.search(TRAINING, text))) or re.search(BALANCE, text): return False
    try: tree = sqlglot.parse_one(sql, dialect="postgres")
    except sqlglot.errors.SqlglotError: return False
    return any(isinstance(n.this, exp.Column) and n.this.name == "termination_date" and isinstance(n.expression, exp.Null)
               and not isinstance(n.parent, (exp.Or, exp.Not)) for n in tree.find_all(exp.Is))

def _past_balance(sql, question):
    """leave_balances holds one line per year, as it stands today. A balance "on 30 June" is not recorded."""
    return "leave_balances" in sql and _on_a_date(question)

def _finish(checked, result, template, lang, user, trace, question=""):
    rows = result["rows"]
    if checked.refuse: return _result(TEXT[checked.refuse][lang], refused=True, trace=trace)
    if _no_team(checked.sql, user): return _result(TEXT["no_team"][lang], checked.sql, result, trace=trace)
    place = _unknown_city(checked.sql)
    if place and (not rows or all(v is None or v == 0 for r in rows for v in r)):
        return _result(TEXT["no_site"][lang].format(place[0], ", ".join(place[1])), checked.sql, result, trace=trace)
    blank = not rows or all(v is None for r in rows for v in r)
    if checked.aggregate and blank:
        return _result(TEXT["small"][lang], refused=True, trace=trace)
    if checked.limited and blank and user["role"] == "manager" and "salar" not in checked.sql and _names_a_report(question, user):
        return _result(TEXT["empty"][lang], checked.sql, result, trace=trace)      # allowed to see it, but nothing is recorded
    # The database kept only the rows this user may see: a total, average or record would be false for the company.
    partial = re.search(r"\b(SUM|AVG|MIN|MAX)\(", checked.sql.upper()) and not _names_a_report(question, user)
    if checked.limited and (user["role"] == "employee" or blank or partial or "COUNT(" in checked.sql.upper()):
        logging.getLogger("sql").info("limited query: %s", checked.sql)
        return _result(TEXT["refused"][lang], refused=True, trace=trace)
    if blank and user["role"] == "hr_admin" and "performance_reviews" in checked.sql:      # say what exists instead
        _, r = run_checked("SELECT DISTINCT review_year FROM performance_reviews ORDER BY review_year", user)
        years = ", ".join(str(y) for y, in r["rows"])
        return _result(TEXT["reviews"][lang].format(years), checked.sql, result, trace=trace)
    text = TEXT["empty"][lang] if blank else write(result, template, lang)
    if not blank and _past_balance(checked.sql, question): text += " " + TEXT["balance_today"][lang]
    if place: text += " " + TEXT["no_site_there"][lang].format(place[0], ", ".join(place[1]))      # one known place, one unknown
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
          "headcount": "effectif", "remaining": "restant", "days": "jours", "salary": "salaire", "rate": "taux", "year": "année", "month": "mois",
          "department": "département", "site": "site", "employees": "salariés", "people": "personnes", "requests": "demandes", "percent": "pourcentage", "percentage": "pourcentage", "change": "évolution", "difference": "écart"}
MONTHS = {"fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split(),
          "en": "January February March April May June July August September October November December".split()}

def label(column, lang):
    words = column.replace("_", " ")
    return " ".join(FRENCH[w] for w in words.split()) if lang == "fr" and all(w in FRENCH for w in words.split()) else words

def write(result, template, lang):
    columns, rows = result["columns"], result["rows"]
    template = re.sub(r"\s+", " ", template).strip()
    for i, c in enumerate(columns):            # month 5 -> May, in the sentence only
        if c in ("month", "mois") and all(isinstance(r[i], (int, float)) and r[i] in range(1, 13) for r in rows):
            rows = [[MONTHS[lang][int(v) - 1] if j == i else v for j, v in enumerate(r)] for r in rows]
    if len(rows) == 1:
        values = {c: show(v, lang) for c, v in zip(columns, rows[0])}
        slots = re.findall(r"\{(\w+)\}", template)
        if len(columns) == 1 and len(slots) == 1: values[slots[0]] = values[columns[0]]
        # Every value must appear, through a slot only: a number written by the model itself is not trusted.
        if slots and set(slots) <= values.keys() and set(columns) <= set(slots) | ({columns[0]} if len(columns) == 1 else set()):
            return re.sub(r"\{(\w+)\}", lambda m: values[m[1]], template)
        if not (template.endswith(":") and not slots and len(columns) > 1):
            return ("Résultat : " if lang == "fr" else "Result: ") + ", ".join(values.values() if len(values) == 1 else (f"{label(c, lang)} {v}" for c, v in values.items())) + "."
    intro = template if template.endswith(":") and "{" not in template else ("Voici le résultat :" if lang == "fr" else "Here is the result:")
    numeric = [any(isinstance(r[i], (int, float)) for r in rows) for i in range(len(columns))]
    lines = []
    for r in rows:
        words = " ".join(show(v, lang) for v, n in zip(r, numeric) if not n)
        several = sum(numeric) > 1                 # "joined 4, left 0" rather than "4, 0"
        numbers = ", ".join((label(c, lang) + " " if several else "") + show(v, lang) for c, v, n in zip(columns, r, numeric) if n)
        lines.append("- " + " : ".join(x for x in (words, numbers) if x))
    return intro + "\n" + "\n".join(lines)
