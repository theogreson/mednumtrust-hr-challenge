"""The only way the chatbot reads HR data: read-only role, identity set for one transaction."""
import datetime, os
from functools import lru_cache
from decimal import Decimal
from psycopg import sql
from psycopg_pool import ConnectionPool

RO_URL = os.getenv("DATABASE_URL", "postgresql://chatbot_ro:change_me@127.0.0.1:5432/mednumtrust")
ROLES = ("employee", "manager", "hr_admin")
MAX_ROWS = 200

@lru_cache(maxsize=None)
def pool():
    return ConnectionPool(RO_URL, min_size=1, max_size=8, open=True, timeout=5)

def to_json(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    return v

def run_checked(sql, user):
    """The function to use: check the query, then run it. Statistics mode cannot be requested by the caller.

    Returns (checked, {columns, rows}). Raises Rejected or psycopg.Error, and then nothing is returned.
    """
    from nl2sql.validator import check
    checked = check(sql, user)
    if checked.refuse: return checked, {"columns": [], "rows": []}
    return checked, _run(checked.sql, user, checked.aggregate)

def _run(query, user, aggregate=False):
    """Internal: no check. Only run_checked and the database tests may call it."""
    if user.get("role") not in ROLES:
        raise PermissionError("unknown role")
    settings = {"app.employee_id": str(int(user["employee_id"])), "app.role": user["role"],
                "app.mode": "aggregate" if aggregate else "row"}
    # the pool ends the transaction on exit, which clears the SET LOCAL identity
    with pool().connection() as con:
        for key, value in settings.items():
            con.execute(sql.SQL("SET LOCAL {} = {}").format(sql.Identifier(*key.split(".")), sql.Literal(value)))
        # prepare=True: the server then rejects several statements in one string
        cur = con.execute(query, prepare=True)
        rows = cur.fetchmany(MAX_ROWS)
        return {"columns": [c.name for c in cur.description], "rows": [[to_json(v) for v in r] for r in rows]}
