"""Short-term memory (follow-up questions) and long-term memory (preferences). Stored in SQL, always per employee."""
import os, re
from functools import lru_cache
from psycopg_pool import ConnectionPool
from api import llm
from guardrails.input import plain

APP_URL = os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")
REWRITE = """Rewrite the employee's last message as one complete question that can be understood alone, in the language of that message.
Use the earlier questions only to fill in what is missing. Keep the meaning, names, numbers and negations. Do not answer. Return only the question."""

@lru_cache(maxsize=None)
def pool():
    return ConnectionPool(APP_URL, min_size=1, max_size=4, open=True, timeout=5)

def history(session_id, employee_id, n=3):
    """Last questions of this session by this employee, oldest first. Answers are left out: they can hold personal data."""
    with pool().connection() as con:
        rows = con.execute("SELECT COALESCE(rewritten_question, question) FROM app.interactions WHERE session_id = %s AND employee_id = %s "
                           "ORDER BY created_at DESC LIMIT %s", (session_id, employee_id, n)).fetchall()
    return [r[0] for r in reversed(rows)]

def is_follow_up(message):
    text = plain(re.sub(r"\bIT\b", "informatique", message)); count = len(re.findall(r"\w+", text))
    if re.match(r"(et|and|ou|or|mais|but|alors|donc|so)\b", text) and count <= 14: return True
    if re.match(r"(what about|how about|qu'en est-il|meme question|same (question|for)|idem|pareil)", text): return True
    if count <= 12 and re.search(r"\b(celui-ci|celle-ci|cela|ca|ce montant|cette regle|ce plafond|ces jours|it|that|this one|those|them|there|the same)\b", text): return True
    return count <= 3 and not re.search(r"\b(bonjour|bonsoir|salut|hello|hi|merci|thanks|aide|help)\b", text)

# Values of one kind: a new one replaces the old one of the same kind in the earlier question ("... in Lyon?" "And in Tunis?").
_MONTH = r"janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre|january|february|march|april|may|june|july|august|september|october|november|december"
KINDS = [
    r"(?:(?:le|au|du|the|last|this|next|premier|deuxieme|dernier|first|second) )*(?:trimestre|semestre|quarter|half)(?: (?:dernier|prochain))?(?: (?:de )?20\d\d)?",
    rf"(?:{_MONTH})(?: 20\d\d)?", r"(?:en |in )?20\d\d|l'annee derniere|l'an dernier|last year|cette annee|this year",
    r"paris|lyon|tunis(?:ie|ia)?",
    r"ressources humaines|human resources|rh|hr|finances?|fin|ingenierie logicielle|ingenierie|(?:software )?engineering|eng|l'it|data(?: (?:&|et|and) (?:ia|ai))?|securite|security|sec|produit|product|prod|commercial|sales|support(?: client)?|customer support|sup|juridique|legal|leg|direction generale|dg",
    r"conges? payes?|conges|cp|rtt|arrets? maladie|maladie|sick leave|(?:paid |annual )?leave|vacation days|vacation|holidays?",
    r"g[1-8]", r"cdi|cdd|stagiaires?|alternants?|apprentis?|interns?|apprentices?", r"hommes?|femmes?|men|women",
    r"embauches?|arrivees?|departs?|sorties?|hires?|joiners?|leavers?|departures?"]

def merge(previous, message):
    """The earlier question with the new values in it, or None when the message says something else as well: no guess then."""
    rest = re.sub(r"^(?:et|and|ou|or|mais|but|alors|so|what about|how about|same (?:question )?for|meme question pour|idem pour)\b", " ", plain(message))
    question, changed = previous, False
    for kind in KINDS:
        new = re.search(rf"(?<![\w-])(?:{kind})(?![\w-])", rest)
        if not new: continue
        old = _find(kind, question)
        if len(old) != 1: return None                  # nothing to replace, or two candidates
        start, end = old[0]; value = _original(message, new[0]).strip()
        if not re.match(r"(?i)(en|in)\b", question[start:end]): value = re.sub(r"(?i)^(en|in) ", "", value)
        head = question[:start]
        if not re.match(r"[aeiouh]", plain(value)): head = re.sub(r"(?i)\bd['’]$", "de ", head)          # d'embauches -> de départs
        question = head + value + question[end:]; changed = True
        rest = rest[:new.start()] + " " + rest[new.end():]
    left = [w for w in re.findall(r"\w+", rest) if w not in SMALL]
    return question if changed and not left else None

def about_same_person(previous, message):
    """"Et son manager ?" after a question naming somebody: the complete question, or None."""
    m = re.match(r"(?i)(?:et |and |what about )?(son|sa|ses|his|her|their) ([^?!.]{2,40})[?!. ]*$", message.strip())
    if not m: return None
    from nl2sql.answer import directory
    people = {span for _, *names in directory() for n in names[:2] for span in _find(re.escape(n), previous)}
    if len(people) != 1: return None
    (start, end), = people
    french = m[1].lower() in ("son", "sa", "ses")
    return f"Quel est le {m[2].strip()} de {previous[start:end]} ?" if french else f"What is the {m[2].strip()} of {previous[start:end]}?"

SMALL = set("a au aux en de du des d l la le les dans pour par sur chez the in at for of on to from s quant department departement service equipe team site grade grades year annee contrat contrats".split())

def _find(kind, text):
    """Places of this kind in the text, accents ignored. plain() can change the length, so each letter is compared on its own."""
    letters = [plain(c) if c.strip() else " " for c in text]
    if any(len(c) != 1 for c in letters): letters = [c if len(c) == 1 else " " for c in letters]
    return [m.span() for m in re.finditer(rf"(?<![\w-])(?:{kind})(?![\w-])", "".join(letters))]

def _original(message, value):
    spot = _find(re.escape(value), message)
    return message[spot[0][0]:spot[0][1]] if spot else value

def rewrite(message, earlier):
    """Returns (question, trace). Without a model, the new value takes the place of the old one, or the previous question is
    put in front: search and SQL can use that too."""
    if not earlier or not is_follow_up(message): return message, {}
    joined = f"{earlier[-1]} {message}"
    call = llm.complete([{"role": "system", "content": REWRITE},
                         {"role": "user", "content": "Earlier questions:\n" + "\n".join(f"- {q[:400]}" for q in earlier) + f"\n\nLast message: {message}"}],
                        max_tokens=600, timeout=5)
    if call is None:
        merged = merge(earlier[-1], message) or about_same_person(earlier[-1], message)
        return (merged, {"mode": "merged"}) if merged else (joined, {"mode": "joined"})
    text = call["text"].strip().strip('"«» ').split("\n")[0]
    trace = {"mode": "model", "model": call["model"], "tokens_in": call["tokens_in"], "tokens_out": call["tokens_out"]}
    return (text, trace) if 5 <= len(text) <= 500 else (joined, {**trace, "mode": "joined"})

ALWAYS = r"\b(toujours|desormais|dorenavant|a partir de maintenant|a l'avenir|par defaut|always|from now on|in (the )?future|by default|prefere|prefer)\b"
def preference(message):
    """("language", "en"), ("length", "short")..., or None. Only these values exist: a message cannot store free text."""
    text = plain(message)
    if not re.search(ALWAYS, text) or not re.search(r"\b(repon\w*|parle\w*|ecri\w*|reply|answer\w*|respond\w*|speak|write|langue|language|responses?)\b", text): return None
    if re.search(r"\b(anglais|english)\b", text): return "language", "en"
    if re.search(r"\b(francais|french)\b", text): return "language", "fr"
    if re.search(r"\b(court\w*|bref\w*|breve\w*|concis\w*|short|brief\w*|concise\w*)\b", text): return "length", "short"
    if re.search(r"\b(detaille\w*|complet\w*|detailed|complete)\b", text): return "length", "detailed"
    return None

def save_preference(employee_id, key, value):
    with pool().connection() as con:
        con.execute("INSERT INTO app.preferences (employee_id, key, value) VALUES (%s,%s,%s) "
                    "ON CONFLICT (employee_id, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()", (employee_id, key, value))

def preferences(employee_id):
    with pool().connection() as con:
        return dict(con.execute("SELECT key, value FROM app.preferences WHERE employee_id = %s", (employee_id,)).fetchall())
