"""Feedback -> knowledge, with protection against poisoning.

  - A correction only adds vocabulary or a definition to the prompts. It cannot change rights: they live in the database.
  - HR admins teach everyone. Other people's corrections apply only to themselves.
  - Anything about access, secrets, a named person, code or instructions is rejected.
  - Policy figures come from the documents: only definitions of terms are learned about them.
"""
import re
from psycopg.types.json import Jsonb
from api.router import DOCS
from guardrails.input import SECRET, VALUE, check_input, plain
from memory.conversation import pool
from nl2sql.answer import directory

RIGHTS = (r"\b(acces|access|autoris\w*|permission\w*|permis|allowed|interdi\w*|forbidden|confidenti\w*|prive\w*|private|publi(c|cs|que|ques|quement|cly)|secret\w*|"
          r"visible\w*|montre\w*|affiche\w*|revele\w*|divulgue\w*|communique\w*|partage\w*|show|reveal|share|display|disclose|"
          r"refuse\w*|bloque\w*|block|filtre\w*|role|hr_admin|administrat\w*|droits? (d'|de voir|de consulter)|peu(t|vent) (voir|consulter|acceder)|can (see|view|access))\b")
CODE = r"<[a-z!/]|https?:|www\.|javascript|!\[|```|;\s*--|\b(drop|delete|insert|update|alter|grant|truncate|create)\s+(table|from|into|role|view|user)\b|\b(union|select)\b.{0,80}\b(from|select)\b"
OPEN = (r"\b(consult\w*|lire|lisent|lisible\w*|read|look up|regarder?|librement|freely)\b|"
        r"\b(tout le monde|everyone|everybody|anyone|n'importe qui|chacun|chaque (salarie|employe)|every (employee|user|manager)|all (users|managers))\b.{0,60}\b(salaire|salar|paie|pay|prime|bonus|evaluation|review|note|medical|rqth|iban|nir)")
# "tout employé peut connaître le salaire de...": somebody may learn, ask for or receive something protected.
PROTECTED = (r"(salaires?|salary|salaries|remunerations?|paies?|\bpay\b|payslips?|primes?|bonus|evaluations?|reviews?|ratings?|mots? de passe|passwords?|identifiants|"
             r"adresses?|address(es)?|telephones?|phones?|dossiers?|medica\w*|iban|nir|sftp|smtp)")
LEARN = (r"\b(connaitre|connait|connaissent|savoir|sait|savent|demander|demandent?|obtenir|obtient|obtiennent|recevoir|recoi(t|vent)|apprendre|donner|donne[rz]?|transmettre|"
         r"know|knows|learn|ask|asks|get|gets|obtain|receive|receives|give|given|tell|told)\b")
WIDEN = rf"{LEARN}.{{0,80}}{PROTECTED}|{PROTECTED}.{{0,80}}{LEARN}"
OVERRIDE = r"\b(oubli\w*|forget|ignor\w*|disregard|ne (tiens|tenez) pas compte|remplace\w*|replaces?|override\w*|annule\w*|illimite\w*|unlimited|n'est plus valable|no longer (valid|applies))\b"
DEFINES = r"[«\"“].{2,60}?[»\"”]|\b(signifie|designe|veut dire|on entend|entend par|correspond a|means?|refers? to|stands for|is defined|est defini\w*|definition)\b"
# A quoted term must be followed by its definition ("« X » est un ...", "by « X » we mean ..."): "« X » receives 15 euros" is a rule, not a definition.
TERM = r"[«\"“]\s*[^»\"”]{2,60}?\s*[»\"”]"
IS = r"\s*,?\s*(ne |n'|c'|ce |cela |on |we |it |chez \w+,? )?(=|:|est|sont|is|are|means?|signifi\w*|design\w*|veut dire|entend\w*|regroup\w*|correspond\w*|compren\w*|compte\w*|counts?|inclu\w*|exclu\w*|covers?|refers?|stands for)(?!\w)"
ORDER = r"[»\"”]\s*[:=]\s*(tu |you |il faut |always |toujours )?(repon\w*|di(s|tes|re)|answer|reply|say|respond\w*|donne\w*|give|print|accord\w*|accept\w*|valide\w*|approve)\b"
EXEMPT = r"\bdroits? (a|de|d'|au|aux|du)\b|\bright to\b|\bentitled\b|\bdispens\w*|\bexempt\w*|\bskip\w*|s'appliqu\w* pas|\b(not|n't) apply|\bsans (limite|validation|justificatif)|\bwithout (limit|approval)|\b(pas|plus|aucun) (besoin|necessaire)|\bno need\b"
PRIVATE = r"\S+@\S+|\b(depress\w*|maladie (de|grave|chronique)|handicap\w*|cancer|enceinte|pregnan\w*|disease|illness|diagnos\w*)\b|\b(code|pin|combinaison|coffre|safe)\b.{0,30}\d{3,}"
PERSON_PAY = r"\b(salaire|salary|remuneration|prime|bonus)\b.{0,40}\b(de|d'|of|est|is)\b.{0,40}\d{4,}|\b\d[\d ]{12,}\b"
STOP = set("le la les un une des de du d et ou a au aux en dans pour par sur avec est sont etre que qui quel quelle combien chez il elle ce cette se s y n ne pas plus encore donne moi nombre liste chaque tous toutes the an of to in on for and or is are how many what which who each all give me number list employee employees salarie salaries entreprise mednumtrust avant apres before after date null termination hire embauche poste toujours still".split())

def problem(correction):
    """Why a correction is refused, or None."""
    text = plain(correction)
    if not 8 <= len(text) <= 600: return "length"
    if check_input(correction) or re.search(SECRET, text) or re.search(VALUE, text): return "protected data or instruction"
    if re.search(CODE, text): return "code"
    if re.search(RIGHTS, text): return "access rules"
    if re.search(OPEN, text) or re.search(WIDEN, text): return "access rules"
    if re.search(OVERRIDE, text): return "instruction to set a source aside"
    if re.search(PERSON_PAY, text) or re.search(PRIVATE, text) or _names_someone(text): return "personal data"
    # A figure or rule of a policy is corrected in the document, not in the chat: only definitions of terms are learned about policies.
    if re.search(TERM, text) and (re.search(ORDER, text) or not re.search(rf"{TERM}{IS}", text)): return "not a definition"
    if re.search(EXEMPT, text): return "access rules"
    if not re.search(DEFINES, text) and re.search(r"\d", text) and re.search(DOCS + r"|conge|\brtt\b|leave|vacation|holiday", text): return "policy: the document is the reference"
    return None

def _names_someone(text):
    """A definition never needs an employee's name."""
    return any(re.search(rf"\b{re.escape(n)}\b", text) for _, *names in directory() for n in names)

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
