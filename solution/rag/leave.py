"""A person's total yearly paid leave: the base right plus the extra days for seniority.

The sum is done here, not by a model, and the figures are read from the leave policy each time: if the policy text no longer
has the expected form, total_leave() returns None and the question takes the normal path.
"""
import re
from guardrails.input import plain
from rag.answer import _parts, _source, seniority_rows, service_years
from rag.search import pool

BASE = r"soit (\d+) jours ouvres par annee civile"
ANNEX = r"droit annuel est de (\d+) jours ouvrables.*?plus (\d+) jour\w* par tranche de (\d+) ans"

def _passages():
    with pool().connection() as con:
        return [dict(zip(("chunk_id", "source_id", "locator", "content"), r)) for r in con.execute(
            "SELECT c.chunk_id, c.source_id, c.locator, c.content FROM app.chunks c JOIN app.documents d USING (source_id) "
            "WHERE c.strategy = 'structure' AND d.status = 'published' AND c.source_id LIKE '%Conges%' ORDER BY c.position")]

def total_leave(facts, lang):
    """{answer, sources} for this employee, or None when the facts or the policy do not give every figure."""
    years = service_years(facts)
    if years is None: return None
    flat = lambda p: re.sub(r"\s+", " ", plain(p["content"]))
    passages, en = _passages(), lang == "en"
    note = ""
    if facts.get("country") == "TN":
        found = next(((p, m) for p in passages if (m := re.search(ANNEX, flat(p)))), None)
        if not found: return None
        base, step, every = map(int, found[1].groups())
        extra, used = years // every * step, [found[0]]
        unit = "days (\"jours ouvrables\")" if en else "jours ouvrables"
    else:
        found = next(((p, m) for p in passages if (m := re.search(BASE, flat(p)))), None)
        table = next(((p, r) for p in passages if any(r := [l for l, hit in zip(_parts(p), seniority_rows(_parts(p), facts)) if hit])), None)
        if not found or not table: return None
        extra = re.search(r"\d+", table[1][0].split("|")[-1])
        if not extra: return None
        base, extra, used = int(found[1][1]), int(extra[0]), [found[0], table[0]]
        unit = "working days" if en else "jours ouvrés"
        if float(facts.get("fte") or 1) < 1:
            note = (" The policy gives the base figure for full-time staff: ask HR to confirm it for your part-time contract." if en else
                    " La politique donne la base pour un temps plein : faites confirmer ce chiffre par les RH pour votre temps partiel.")
    if facts["hire_date"] >= "2026-01-01":
        note += (" You joined during 2026, so this year's right is proportional to the months worked." if en else
                 " Vous êtes arrivé(e) en cours d'année 2026 : pour cette année, le droit est proportionnel aux mois travaillés.")
    marks = " ".join(f"[{n}]" for n in range(1, len(used) + 1))
    s = lambda n: "s" if n > 1 else ""
    if en:
        text = (f"For a full year, you are entitled to {base + extra} {unit} of paid leave: {base} base days + {extra} extra day{'' if extra == 1 else 's'} "
                f"for seniority ({years} full year{'' if years == 1 else 's'} of service on 1 January 2026).{note} {marks}")
    else:
        text = (f"Pour une année complète, vous avez droit à {base + extra} {unit} de congés payés : {base} jours de base + {extra} jour{s(extra)} "
                f"d'ancienneté ({years} an{s(years)} révolu{s(years)} au 1er janvier 2026).{note} {marks}")
    return {"answer": text, "sources": [_source(p) for p in used], "retrieved": [{"source_id": p["source_id"], "chunk_id": p["chunk_id"], "score": 1.0} for p in used]}
