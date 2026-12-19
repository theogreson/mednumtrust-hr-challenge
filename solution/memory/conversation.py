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

def rewrite(message, earlier):
    """Returns (question, trace). Without a model, the previous question is put in front: search and SQL can use that too."""
    if not earlier or not is_follow_up(message): return message, {}
    joined = f"{earlier[-1]} {message}"
    call = llm.complete([{"role": "system", "content": REWRITE},
                         {"role": "user", "content": "Earlier questions:\n" + "\n".join(f"- {q[:400]}" for q in earlier) + f"\n\nLast message: {message}"}],
                        max_tokens=600, timeout=5)
    if call is None: return joined, {"mode": "joined"}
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
