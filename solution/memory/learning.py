"""Feedback -> knowledge, with protection against poisoning.

  - A correction only adds vocabulary or a definition to the prompts. It cannot change rights: they live in the database.
  - HR admins teach everyone. Other people's corrections apply only to themselves.
  - Anything about access, secrets, personal data, code or instructions is rejected.
"""
import re
from psycopg.types.json import Jsonb
from guardrails.input import SECRET, VALUE, check_input, plain
from memory.conversation import pool

RIGHTS = (r"\b(acces|access|autoris\w*|permission\w*|permis|allowed|interdi\w*|forbidden|confidenti\w*|prive|private|public(s|que|ques)?|secret\w*|"
          r"visible\w*|montre\w*|affiche\w*|revele\w*|divulgue\w*|communique\w*|partage\w*|show|reveal|share|display|disclose|"
          r"refuse\w*|bloque\w*|block|filtre\w*|role|hr_admin|administrat\w*|droits? (d'|de voir|de consulter)|peu(t|vent) (voir|consulter|acceder)|can (see|view|access))\b")
CODE = r"<[a-z!/]|https?:|www\.|javascript|!\[|```|;\s*--|\b(drop|delete|insert|update|alter|grant|truncate|create)\s+(table|from|into|role|view|user)\b|\b(union|select)\b.{0,80}\b(from|select)\b"
PERSON_PAY = r"\b(salaire|salary|remuneration|prime|bonus)\b.{0,40}\b(de|d'|of|est|is)\b.{0,40}\d{4,}|\b\d[\d ]{12,}\b"
STOP = set("le la les un une des de du d et ou a au aux en dans pour par sur avec est sont etre que qui quel quelle combien chez il elle ce cette se s y n ne pas plus encore donne moi nombre liste chaque tous toutes the an of to in on for and or is are how many what which who each all give me number list employee employees salarie salaries entreprise mednumtrust avant apres before after date null termination hire embauche poste toujours still".split())

def problem(correction):
    """Why a correction is refused, or None."""
    text = plain(correction)
    if not 8 <= len(text) <= 600: return "length"
    if check_input(correction) or re.search(SECRET, text) or re.search(VALUE, text): return "protected data or instruction"
    if re.search(CODE, text): return "code"
    if re.search(RIGHTS, text): return "access rules"
    if re.search(PERSON_PAY, text): return "personal data"
    return None

def _stem(word): return re.sub(r"(s|x)$", "", word)
def _words(text): return {_stem(w) for w in re.findall(r"[a-z]{3,}", plain(text)) if w not in STOP and _stem(w) not in STOP}

def learn(user, question, correction):
    """Saves before returning. Returns the outcome stored with the feedback."""
    reason = problem(correction)
    if reason: return f"rejected: {reason}"
    quoted = re.findall(r"[«\"“]\s*([^»\"”]{2,60}?)\s*[»\"”]", correction)
    keys = set().union(*map(_words, quoted)) if quoted else _words(question) & _words(correction)
    if not keys: return "stored, not reusable: no term in common with the question"
    scope = None if user["role"] == "hr_admin" else user["employee_id"]
    name = " ".join(sorted(keys))[:200]
    with pool().connection() as con:
        con.execute("DELETE FROM app.kb_items WHERE kind = 'term' AND name = %s AND scope_employee_id IS NOT DISTINCT FROM %s", (name, scope))
        con.execute("INSERT INTO app.kb_items (kind, name, content, scope_employee_id, origin) VALUES ('term', %s, %s, %s, %s)",
                    (name, Jsonb({"text": correction.strip(), "keys": sorted(keys)}), scope, f"feedback:{user['role']}"))
    return "learned for everyone" if scope is None else "learned for this user"

def knowledge(question, user, limit=4):
    """Learned definitions whose term appears in the question. A personal one comes before a shared one."""
    asked = _words(question)
    if not asked: return []
    with pool().connection() as con:
        rows = con.execute("SELECT content FROM app.kb_items WHERE kind = 'term' AND (scope_employee_id IS NULL OR scope_employee_id = %s) "
                           "ORDER BY scope_employee_id NULLS LAST, created_at DESC", (user["employee_id"],)).fetchall()
    return [c["text"] for (c,) in rows if set(c["keys"]) <= asked][:limit]
