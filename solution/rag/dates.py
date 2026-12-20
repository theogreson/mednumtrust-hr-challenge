"""Date questions answered without a model (E42): when the next seniority bracket starts, and whether probation has ended.

The rules are read from the policy text each time, like rag/leave.py: the seniority table of the leave policy ("Ancienneté: 5 ans
à moins de 10 ans | ... 1 jour"), the Tunis annex ("plus 1 jour par tranche de 5 ans") and the probation table of the onboarding
guide ("Catégorie: Cadres (G5-G8) | Durée initiale: 4 mois"). Only the asker's own hire date, grade, contract and country are used,
on this machine. If the text no longer has the expected form, the function returns None and the question takes the normal path.
"""
import calendar, re
from datetime import date
from guardrails.input import plain
from rag.answer import _parts, _source
from rag.leave import ANNEX
from rag.search import pool

TODAY = date(2026, 12, 1)                 # the project's date, as in the rest of the bot
MINE = r"\b(je|j'|ma|mon|mes|moi|i|my|me|am i)\b"
NEXT_SENIORITY = r"\b(quand|a partir de quand|en quelle annee|quelle annee|when|from when|which year|what year)\b"
SENIORITY = r"\b(anciennete|seniority)\b"
PROBATION = r"\b(periode d'essai|essai|probation(ary)?( period)?|trial period)\b"
ENDED = r"\b(terminee?s?|finie?s?|achevee?s?|fin|finit|se termine|prend fin|quand|over|ended|finished|end|ends|done|when)\b"

# "Can I work from home when my probation is over?" is about remote work: the probation period is only a condition (E57).
OTHER_SUBJECT = r"\b(teletrav\w*|telework\w*|remote\w*|from home|preavis|notice|demission\w*|resign\w*|quit|quitter|conges?|leave|rtt|holidays?|vacation|mutuelle|insurance|formation|training|mobilite|mobility|postuler|apply|salaire|salary|prime|bonus)\b"

def asks_next_seniority(question):
    q = plain(question)
    return bool(re.search(NEXT_SENIORITY, q) and re.search(SENIORITY, q) and re.search(MINE, q))

def asks_probation_end(question):
    q = plain(question)
    return bool(re.search(PROBATION, q) and re.search(ENDED, q) and re.search(MINE, q) and not re.search(OTHER_SUBJECT, q))

def _passages(pattern):
    with pool().connection() as con:
        return [dict(zip(("chunk_id", "source_id", "locator", "content"), r)) for r in con.execute(
            "SELECT c.chunk_id, c.source_id, c.locator, c.content FROM app.chunks c JOIN app.documents d USING (source_id) "
            "WHERE c.strategy = 'structure' AND d.status = 'published' AND c.source_id LIKE %s ORDER BY c.position", (pattern,))]

def years_on(day, hired):
    """Full years of service on a given day."""
    return day.year - hired.year - ((day.month, day.day) < (hired.month, hired.day))

def _add_months(day, months):
    m = day.month - 1 + months
    year, month = day.year + m // 12, m % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))

def _brackets(passage):
    """[(lowest years, extra days, row)] of the seniority table, or [] if the text has another form."""
    out = []
    for row in _parts(passage):
        cell = plain(row.split("|")[0])
        if not cell.startswith("anciennete") or "|" not in row: continue
        days = re.search(r"\d+", row.split("|")[-1])
        low = re.search(r"(\d+) ans? (a moins|et|ou)", cell)
        if days is None or not (low or re.search(r"moins de \d+", cell)): return []
        out.append((int(low[1]) if low else 0, int(days[0]), row))
    return sorted(out)

def next_seniority(facts, lang):
    """{answer, sources, retrieved} or None."""
    try: hired = date.fromisoformat((facts or {}).get("hire_date") or "")
    except ValueError: return None
    en = lang == "en"
    now = years_on(date(TODAY.year, 1, 1), hired)
    flat = lambda p: re.sub(r"\s+", " ", plain(p["content"]))
    passages = _passages("%Conges%")
    if facts.get("country") == "TN":
        found = next(((p, m) for p in passages if (m := re.search(ANNEX, flat(p)))), None)
        if not found: return None
        _, step, every = map(int, found[1].groups())
        target = (now // every + 1) * every
        days, used = (target // every) * step, found[0]
    else:
        used = next((p for p in passages if _brackets(p)), None)
        if used is None: return None
        higher = [(low, days) for low, days, _ in _brackets(used) if low > now]
        if not higher:
            text = ("You are already in the highest seniority bracket: no further days are added. [1]" if en else
                    "Vous êtes déjà dans la tranche d'ancienneté la plus haute : aucun jour supplémentaire ne s'ajoute. [1]")
            return _out(text, used)
        target, days = higher[0]
    year = next(y for y in range(TODAY.year + 1, TODAY.year + 60) if years_on(date(y, 1, 1), hired) >= target)
    s = lambda n: "" if n == 1 else "s"
    if facts.get("country") == "TN":                     # the Tunis annex gives no date: say that the 1 January is our reading
        why = ("seniority is counted here on 1 January, as in the general policy; the Tunis annex gives no date" if en else
               "l'ancienneté est comptée ici au 1er janvier, comme dans la règle générale ; l'annexe Tunis ne donne pas de date")
    else: why = "the policy counts seniority on 1 January" if en else "l'ancienneté est comptée au 1er janvier"
    if en:
        text = (f"From 1 January {year}, you will have {target} full years of service, and the seniority right becomes {days} extra "
                f"day{s(days)} per year ({why}). [1]")
    else:
        text = (f"À partir du 1er janvier {year}, vous aurez {target} ans d'ancienneté révolus : le droit passe à {days} jour{s(days)} "
                f"supplémentaire{s(days)} par an ({why}). [1]")
    return _out(text, used)

def _category(rows, facts):
    """The probation row for this contract and grade: "CDD", or the row whose "(G5-G8)" range holds the grade."""
    grade = int(re.sub(r"\D", "", facts.get("grade") or "") or 0)
    for row in rows:
        cell = row.split("|")[0]
        if facts.get("contract_type") == "CDD":
            if re.search(r"\bCDD\b", cell): return row
            continue
        m = re.search(r"\(G(\d)(?:-G(\d))?\)", cell)
        if m and int(m[1]) <= grade <= int(m[2] or m[1]): return row
    return None

def probation_end(facts, lang):
    """{answer, sources, retrieved} or None."""
    try: hired = date.fromisoformat((facts or {}).get("hire_date") or "")
    except ValueError: return None
    en = lang == "en"
    used = next((p for p in _passages("%Onboarding%") if "essai" in plain(p["content"].split("\n")[0])), None)
    if used is None: return None
    row = _category([r for r in _parts(used) if "|" in r], facts)
    months = re.search(r"Durée initiale: (\d+) mois", row or "")
    if not months: return None                      # CDD (counted in days of contract) or a text of another form
    end = _add_months(hired, int(months[1]))
    renewal = re.search(r"Renouvellement: ([^|]+)", row)
    day = end.strftime("%d/%m/%Y") if not en else end.isoformat()
    if end <= TODAY:
        text = (f"Yes. Your probation period ({months[1]} months for your category) ended on {day}"
                + (f", or {months[1]} months later if it was renewed (renewal in the policy: '{renewal[1].strip()}')" if renewal and "non" not in plain(renewal[1]) else "") + ". [1]"
                if en else
                f"Oui. Votre période d'essai ({months[1]} mois pour votre catégorie) s'est terminée le {day}"
                + (f", ou {months[1]} mois plus tard si elle a été renouvelée (renouvellement : {renewal[1].strip()})" if renewal and "non" not in plain(renewal[1]) else "") + ". [1]")
    else:
        text = (f"Not yet. Your probation period ({months[1]} months for your category) ends on {day}, unless it is renewed. [1]" if en else
                f"Pas encore. Votre période d'essai ({months[1]} mois pour votre catégorie) se termine le {day}, sauf renouvellement. [1]")
    return _out(text, used)

def _out(text, used):
    return {"answer": text, "sources": [_source(used)], "retrieved": [{"source_id": used["source_id"], "chunk_id": used["chunk_id"], "score": 1.0}]}
