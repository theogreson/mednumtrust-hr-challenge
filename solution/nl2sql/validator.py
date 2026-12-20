"""Check a SQL query before it runs. The database has its own protections: this is a second, independent layer.

check(sql, user) -> Checked(sql, aggregate, limited, refuse), or raises Rejected with a message the model can use to correct itself.

  aggregate  run it with run_select(..., aggregate=True). Only set when the query returns counts, sums or averages,
             and after adding a condition that removes every group of fewer than 5 people.
  limited    the query reads personal data of other people in row mode. The database hides the rows this user may
             not see, so an empty or small result can mean "not allowed" and must not be presented as a fact.
  refuse     do not run it, and say why: "team" (a manager's salary figure that is not about their team: the database
             would keep only the team and the result would look like a company figure) or "precise" (a filter so fine
             that subtracting two statistics would give one person's value).

The model writes :me for the signed-in employee. The real id is inserted here, so it is never sent to the model.
"""
import re
from dataclasses import dataclass
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify

TODAY = "2026-12-01"
MIN_GROUP = 5
SCHEMA = {t: {c: "text" for c in cols.split()} for t, cols in {
    "sites": "site_id name city country",
    "departments": "department_id code name cost_center head_employee_id",
    "job_positions": "position_id title job_family grade is_manager",
    "salary_grid": "grade min_salary max_salary status_label",
    "employees": "employee_id employee_code first_name last_name work_email gender birth_date hire_date termination_date "
                 "termination_reason contract_type department_id position_id manager_id site_id work_mode fte status",
    "salaries": "salary_id employee_id effective_date base_salary bonus_target_pct change_reason",
    "current_salaries": "employee_id base_salary bonus_target_pct effective_date",
    "leave_types": "leave_type_code label paid",
    "leave_requests": "request_id employee_id leave_type_code start_date end_date working_days status approver_id created_at",
    "leave_balances": "employee_id year leave_type_code accrued_days taken_days carried_over_days",
    "trainings": "training_id title category provider duration_hours cost_eur mandatory",
    "training_enrollments": "enrollment_id employee_id training_id session_date status score",
    "performance_reviews": "review_id employee_id review_year reviewer_id rating objectives_met_pct comments",
    "job_postings": "posting_id title department_id position_id site_id open_date close_date status headcount",
    "applications": "application_id posting_id candidate_ref source stage applied_date last_update",
}.items()}
PERSONAL_TABLES = {"salaries", "current_salaries", "leave_requests", "leave_balances", "training_enrollments", "performance_reviews", "applications"}
PERSONAL_COLUMNS = {"gender", "birth_date", "hire_date", "termination_date", "termination_reason", "contract_type",
                    "work_mode", "fte", "status"}                       # of employees
IDENTIFYING = {"employee_id", "employee_code", "first_name", "last_name", "work_email", "manager_id", "approver_id",
               "reviewer_id", "head_employee_id", "candidate_ref", "application_id", "request_id", "enrollment_id",
               "review_id", "salary_id", "birth_date", "comments"}
FUNCTIONS = {"Count", "Sum", "Avg", "Min", "Max", "Round", "Coalesce", "Cast", "TryCast", "Nullif", "Abs", "Extract", "Case", "If",
             "Lower", "Upper", "Trim", "Concat", "Floor", "Ceil", "DateTrunc", "TimestampTrunc", "RowNumber", "Rank",
             "DenseRank", "GroupConcat", "Exists", "Greatest", "Least", "And", "Or", "Xor", "Substring", "Date", "DateDiff"}
NOW = (exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentDatetime, exp.CurrentTime)

class Rejected(Exception):
    pass

@dataclass(frozen=True)
class Checked:
    sql: str
    aggregate: bool = False
    limited: bool = False
    refuse: str | None = None

def check(sql, user):
    tree = _parse(sql)
    _only_reads(tree)
    _known_names(tree)
    me, role = int(user["employee_id"]), user["role"]
    for p in list(tree.find_all(exp.Placeholder)):
        if p.name != "me": raise Rejected("The only parameter allowed is :me.")
        p.replace(exp.Literal.number(me))
    personal = _personal_columns(tree)
    if role == "hr_admin" and "birth_date" not in personal:
        return Checked(_render(tree))
    if not personal or _about(tree, "employee_id", me):
        return Checked(_render(tree))
    salaries = any(t.name in ("salaries", "current_salaries") for t in tree.find_all(exp.Table))
    if role == "manager" and _about(tree, "manager_id", me) and not salaries:
        return Checked(_render(tree))
    if role == "manager" and salaries and not _about(tree, "manager_id", me) and not _names_someone(tree):
        return Checked(_render(tree), refuse="team")
    protected = _protect_groups(tree, me)
    if protected is not None:
        if (personal & PERSONAL_TABLES or "birth_date" in personal) and _too_precise(protected):
            return Checked(_render(tree), refuse="precise")
        return Checked(_render(protected), aggregate=True)
    return Checked(_render(tree), limited=True)

def _render(tree):
    return tree.sql(dialect="postgres", comments=False)

def _parse(sql):
    if len(sql) > 6000: raise Rejected("The query is too long.")
    try: trees = [t for t in sqlglot.parse(sql, dialect="postgres") if t is not None]
    except SqlglotError as e: raise Rejected(f"SQL syntax error: {str(e)[:200]}") from None
    if len(trees) != 1: raise Rejected("Write exactly one SELECT statement.")
    tree = trees[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)): raise Rejected("Only SELECT is allowed.")
    return tree

def _only_reads(tree):
    for node in tree.walk():
        if isinstance(node, (exp.DML, exp.DDL, exp.Command, exp.Into, exp.Lock)) and not isinstance(node, exp.Query):
            raise Rejected("Only SELECT is allowed.")
        if isinstance(node, NOW):
            node.replace(exp.cast(exp.Literal.string(TODAY), "date"))
        elif isinstance(node, exp.Anonymous) and node.name.upper() == "AGE" and len(node.expressions) in (1, 2):
            if len(node.expressions) == 1:          # AGE(x) counts from the server's clock: use the project's date
                node.set("expressions", [exp.cast(exp.Literal.string(TODAY), "date"), node.expressions[0]])
        elif isinstance(node, exp.Func) and type(node).__name__ not in FUNCTIONS:
            name = node.name if isinstance(node, exp.Anonymous) else type(node).__name__
            raise Rejected(f"Function not allowed: {name}.")

def _known_names(tree):
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    if ctes & SCHEMA.keys(): raise Rejected("Do not give a WITH block the name of a table.")
    for t in tree.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier): raise Rejected("Only plain tables are allowed in FROM.")
        if t.db or t.catalog: raise Rejected("Write table names without a schema.")
        if t.name.lower() not in SCHEMA.keys() | ctes: raise Rejected(f"Table not allowed: {t.name}.")
    try:
        qualify(tree.copy(), schema=SCHEMA, dialect="postgres", quote_identifiers=False)
    except SqlglotError as e:
        raise Rejected(f"Column problem: {str(e)[:200]}") from None

def _sources(select):
    """alias -> table name, for the FROM and JOIN of one SELECT."""
    return {t.alias_or_name: t.name.lower() for t in select.find_all(exp.Table)}

def _tables_of(column, sources):
    """Tables a column may come from (all candidates when it is not qualified)."""
    if column.table: return {sources.get(column.table)} - {None}
    return {t for t in sources.values() if column.name in SCHEMA.get(t, ())}

def _personal_columns(tree):
    """Names of personal tables and columns used, apart from `termination_date IS NULL`, which is true of the directory."""
    sources, found = _sources(tree), set()
    found |= set(sources.values()) & PERSONAL_TABLES
    for c in tree.find_all(exp.Column):
        if c.name in PERSONAL_COLUMNS and "employees" in _tables_of(c, sources):
            active = c.name == "termination_date" and isinstance(c.parent, exp.Is) and isinstance(c.parent.expression, exp.Null) \
                     and not isinstance(c.parent.parent, exp.Not)
            if not active: found.add(c.name)
    if any(isinstance(s, exp.Star) and not isinstance(s.parent, exp.Count) for s in tree.find_all(exp.Star)) and "employees" in sources.values():
        found.add("*")
    return found

def _about(tree, column, me):
    """True when every SELECT that reads personal data is tied to the user by a required condition `column = me`,
    directly or through `employee_id = employee_id` of an outer query that is."""
    if isinstance(tree, exp.SetOperation): return False
    for select in tree.find_all(exp.Select):
        own = {t.alias_or_name: t.name.lower() for t in select.find_all(exp.Table) if t.find_ancestor(exp.Select) is select}
        if not set(own.values()) & (PERSONAL_TABLES | {"employees"}): continue
        where = select.args.get("where")
        terms = [] if not where else list(where.this.flatten()) if isinstance(where.this, exp.And) else [where.this]
        if not any(_ties(t, column, me, own) for t in terms): return False
    return True

def _names_someone(tree):
    """True when the query picks people by name, e-mail or code: the database then decides whether they may be seen."""
    return any(c.name in {"first_name", "last_name", "work_email", "employee_code", "employee_id"} and c.find_ancestor(exp.Where)
               and not any(isinstance(o, exp.Column) for o in (e.this, e.expression) if o is not c)
               for e in tree.find_all(exp.EQ, exp.ILike, exp.Like) for c in e.find_all(exp.Column))

def _too_precise(tree):
    """True when moving one filter a little could add or remove one person, so that two allowed statistics, subtracted,
    give that person's value. Dates of people count by whole years only, and nobody can be left out with "not"."""
    sources = _sources(tree)
    for c in tree.find_all(exp.Column):
        if c.find_ancestor(exp.AggFunc): continue
        tables, outer = _tables_of(c, sources), c.find_ancestor(exp.Where, exp.Join)
        if "employees" in tables and c.name in {"hire_date", "birth_date", "termination_date"} and not _whole_years(c): return True
        if "employees" in tables and c.name == "fte" and outer: return True
        if outer and (tables & {"job_positions", "departments", "sites"} or ("employees" in tables and c.name not in {"status", "contract_type", "termination_date"})):
            if c.find_ancestor(exp.Not) or (isinstance(c.parent, exp.NEQ)): return True
    return False

def _whole_years(column):
    node, parent = column, column.parent
    while isinstance(parent, (exp.Paren, exp.Cast)): node, parent = parent, parent.parent
    if isinstance(parent, exp.Is) and isinstance(parent.expression, exp.Null): return True
    if isinstance(parent, exp.Extract): return parent.name.upper() == "YEAR"
    if isinstance(parent, (exp.DateTrunc, exp.TimestampTrunc)): return str(parent.args.get("unit")).strip("'").upper() == "YEAR"
    first, last = r"\d{4}-01-01", r"\d{4}-12-31"
    if isinstance(parent, exp.Between): return parent.this is node and _is_day(parent.args["low"], first) and _is_day(parent.args["high"], last)
    if not isinstance(parent, (exp.LT, exp.LTE, exp.GT, exp.GTE)): return False
    left = parent.this is node
    other = parent.expression if left else parent.this
    if isinstance(other, exp.Column): return True                      # two dates of the same row
    # from 1 January on, or up to 31 December: both cut between two years
    before_first = isinstance(parent, (exp.LT, exp.GTE) if left else (exp.GT, exp.LTE))
    return _is_day(other, first if before_first else last)

def _is_day(node, pattern):
    while isinstance(node, (exp.Paren, exp.Cast)): node = node.this
    return isinstance(node, exp.Literal) and bool(re.fullmatch(pattern, node.name))

def _ties(term, column, me, own):
    if not isinstance(term, exp.EQ): return False
    a, b = term.this, term.expression
    if isinstance(a, exp.Literal): a, b = b, a
    if not isinstance(a, exp.Column): return False
    if isinstance(b, exp.Literal): return a.name == column and not b.is_string and b.name == str(me)
    return isinstance(b, exp.Column) and a.name == b.name == "employee_id" and bool(a.table and b.table) \
        and (a.table in own) != (b.table in own)

def _protect_groups(tree, me):
    """Return the query with groups under MIN_GROUP people removed, or None if it is not a simple statistic.

    Deliberately strict: anything that could single out a person returns None.
    """
    if not isinstance(tree, exp.Select) or len(list(tree.find_all(exp.Select))) != 1: return None
    if tree.args.get("having") or tree.args.get("distinct") or tree.args.get("with_") or tree.args.get("with"): return None
    if list(tree.find_all(exp.Window, exp.Filter, exp.Case, exp.If, exp.Coalesce, exp.Nullif, exp.Min, exp.Max, exp.GroupConcat)): return None
    tree = tree.copy()
    sources = _sources(tree)
    group = tree.args.get("group")
    keys = list(group.expressions) if group else []
    keys = [tree.expressions[int(k.name) - 1].unalias() if isinstance(k, exp.Literal) and k.name.isdigit()
            and 0 < int(k.name) <= len(tree.expressions) else k for k in keys]
    aliases = {p.alias: p.unalias() for p in tree.expressions if p.alias}
    keys = [aliases.get(k.name, k) if isinstance(k, exp.Column) and not k.table else k for k in keys]
    has_aggregate = False
    for p in tree.expressions:
        p = p.unalias()
        if p in keys: continue
        aggregates = list(p.find_all(exp.AggFunc))
        if not aggregates: return None
        has_aggregate = True
        inside = {id(c) for a in aggregates for c in a.find_all(exp.Column)}
        if any(id(c) not in inside for c in p.find_all(exp.Column)): return None
    if not has_aggregate: return None
    # No condition, key or order may point at one person. Joins between two columns are fine.
    for c in tree.find_all(exp.Column):
        if c.name not in IDENTIFYING: continue
        parent = c.parent
        if isinstance(parent, exp.EQ):
            other = parent.expression if parent.this is c else parent.this
            if isinstance(other, exp.Column): continue
            if c.name == "manager_id" and isinstance(other, exp.Literal) and other.name == str(me): continue
        if c.find_ancestor(exp.Count): continue
        if c.name == "birth_date" and c.find_ancestor(exp.Avg): continue
        return None
    people = [exp.column("employee_id", table=a) for a, t in sources.items() if "employee_id" in SCHEMA[t]]
    if "applications" in sources.values(): people += [exp.column("application_id", table=a) for a, t in sources.items() if t == "applications"]
    if not people: return None
    conditions = [exp.Count(this=exp.Distinct(expressions=[p.copy()])) for p in people]
    # An average over a nullable column only describes the people who have a value.
    for a in list(tree.find_all(exp.AggFunc)):
        if isinstance(a.this, exp.Star): continue
        value = a.this.expressions[0] if isinstance(a.this, exp.Distinct) else a.this
        for p in people:
            case = exp.Case(ifs=[exp.If(this=exp.Not(this=exp.Is(this=exp.paren(value.copy()), expression=exp.Null())), true=p.copy())])
            conditions.append(exp.Count(this=exp.Distinct(expressions=[case])))
    return tree.having(exp.and_(*[exp.GTE(this=c, expression=exp.Literal.number(MIN_GROUP)) for c in conditions]), copy=False)
