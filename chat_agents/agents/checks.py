"""Checks made by code, not by the LLM, before a query is run and after it fails.

A wrong join is the most dangerous mistake a text-to-SQL agent makes: the query runs, returns a normal-looking table, and every
number in it is wrong. PostgreSQL does not complain, and a small model reviewing its own work usually does not notice.
"""
import difflib
import re

import sqlglot
from sqlglot import exp

from catalog.retriever import words


def join_problem(query: str, catalog: dict) -> str | None:
    """What is wrong with the way this query joins the mart views, or None. Every pair of views must meet on a line of the join graph."""
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None  # PostgreSQL will give a better error message than we can
    known = {frozenset([(j["from"], j["from_column"]), (j["to"], j["to_column"])]) for j in catalog["joins"]}
    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}

    for select in tree.find_all(exp.Select):
        sources = [select.args.get("from_") or select.args.get("from")] + (select.args.get("joins") or [])
        tables = [s.this for s in sources if s is not None and isinstance(s.this, exp.Table)]
        views = {t.alias_or_name: t.name for t in tables if t.name not in ctes and t.name in catalog["views"]}
        if len(views) < 2 or len(views) != len([s for s in sources if s is not None]):
            continue  # one view, or a join with a subquery or CTE, which the graph says nothing about

        linked = {a: {a} for a in views}  # groups of views that are connected so far
        for eq in select.find_all(exp.EQ):
            left, right = eq.left, eq.right
            if eq.find_ancestor(exp.Select) is not select or not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
                continue
            a, b = left.table, right.table
            if a in views and b in views and a != b and (
                    frozenset([(views[a], left.name), (views[b], right.name)]) in known or (views[a] == views[b] and left.name == right.name)):
                group = linked[a] | linked[b]
                for v in group:
                    linked[v] = group
        for join in select.args.get("joins") or []:  # JOIN ... USING (column)
            using = [c.name for c in join.args.get("using") or []]
            b = join.this.alias_or_name
            for a in views:
                if a != b and any(frozenset([(views[a], c), (views[b], c)]) in known for c in using):
                    group = linked[a] | linked[b]
                    for v in group:
                        linked[v] = group

        first = next(iter(views))
        loose = [views[a] for a in views if a not in linked[first]]
        if loose:
            names = set(views.values())
            allowed = [f"mart.{j['from']}.{j['from_column']} = mart.{j['to']}.{j['to_column']}" for j in catalog["joins"] if j["from"] in names and j["to"] in names]
            return (f"Wrong join: mart.{loose[0]} is not connected to mart.{views[first]} by an allowed join, so every number would be wrong. "
                    + (f"Allowed between these views: {'; '.join(allowed)}." if allowed else "These views cannot be joined. Use views listed under JOINS, or a single view."))
    return None


def borrowed_column(query: str, catalog: dict) -> str | None:
    """A column in a subquery that its own view does not have, but the outer query does.

        SELECT ... FROM mart.fct_loans WHERE customer_id IN (SELECT customer_id FROM mart.dim_card WHERE product_type = 'CREDIT_CARD')

    dim_card has no product_type, so PostgreSQL quietly takes the one of fct_loans. No error, wrong number.
    """
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    for select in tree.find_all(exp.Select):
        if select.find_ancestor(exp.Select) is None:
            continue
        sources = [s.this for s in [select.args.get("from_") or select.args.get("from")] + (select.args.get("joins") or []) if s is not None]
        if not sources or not all(isinstance(t, exp.Table) and t.name not in ctes and t.name in catalog["views"] for t in sources):
            continue
        own = {c["name"] for t in sources for c in catalog["views"][t.name]["columns"]} | {e.alias for e in select.expressions if e.alias}
        for column in select.find_all(exp.Column):
            if not column.table and column.name not in own and column.find_ancestor(exp.Select) is select:
                return f'UndefinedColumn: column "{column.name}" does not exist in the subquery on mart.{sources[0].name}.'
    return None


def unknown_value(query: str, catalog: dict) -> str | None:
    """A filter on a value that never occurs, like card_type = 'CREDIT_CARD' when the values are CREDIT and DEBIT. It runs and returns 0."""
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    known = {}
    for t in tree.find_all(exp.Table):
        for c in catalog["views"].get(t.name, {}).get("columns", []):
            if c.get("values"):
                known.setdefault(c["name"], set()).update(c["values"])
    for cond in tree.find_all(exp.EQ, exp.In):
        column = cond.this
        if isinstance(column, exp.Column) and column.name in known:
            for e in cond.expressions if isinstance(cond, exp.In) else [cond.expression]:
                if isinstance(e, exp.Literal) and e.is_string and e.this not in known[column.name]:
                    return (f"'{e.this}' is not a value of {column.name}. Its values are: {', '.join(sorted(known[column.name]))}. "
                            "Use the one the question means, or send the same query again if none fits.")
    return None


def half_a_rule(query: str, catalog: dict) -> str | None:
    """A note asks for two filters together ("for card spending filter usage_type = ... and auth_status = ...") and the query has only one."""
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    mentioned = {c.name for c in tree.find_all(exp.Column)}
    literals = {e.this for e in tree.find_all(exp.Literal)}
    for t in tree.find_all(exp.Table):
        for sentence in re.split(r"(?<=\.)\s", catalog["views"].get(t.name, {}).get("description", "")):
            rule = dict(re.findall(r"(\w+) = '(\w+)'", sentence))
            missing = [c for c in rule if c not in mentioned]
            followed = [c for c in rule if c in mentioned and rule[c] in literals]
            if missing and followed and len(followed) + len(missing) == len(rule):
                return (f"The notes say: {sentence} This query has no filter on {missing[0]}. Add {missing[0]} = '{rule[missing[0]]}', "
                        "or send the same query again if the question wants the other rows too.")
    return None


def cancelled_filter(query: str) -> str | None:
    """count(*) FILTER (WHERE auth_status = 'DECLINED') ... WHERE auth_status = 'APPROVED' is always 0, and with the same value always 100%."""
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    for select in tree.find_all(exp.Select):
        where = select.args.get("where")
        if not where:
            continue
        condition = where.this
        parts = condition.flatten() if isinstance(condition, exp.And) else [condition]
        fixed = {p.this.name: p.expression.this for p in parts if isinstance(p, exp.EQ) and isinstance(p.this, exp.Column) and isinstance(p.expression, exp.Literal)}
        for f in select.find_all(exp.Filter):
            for eq in f.expression.find_all(exp.EQ):
                if isinstance(eq.this, exp.Column) and eq.this.name in fixed and f.find_ancestor(exp.Select) is select:
                    c = eq.this.name
                    return (f"WHERE {c} = '{fixed[c]}' already removes every other {c}, so FILTER (WHERE {eq.sql(dialect='postgres')}) cannot work. "
                            f"Take {c} out of the WHERE and keep it only inside FILTER.")
    return None


def counts_other_rows(query: str, question: str, catalog: dict) -> str | None:
    """"How many fraud cases per rule" needs a join with the alerts, and then count(*) counts alerts: three alerts of one case count as three.

    Looks up what the question counts (the words right after "how many") and whether the query counts rows of a view that has several
    rows for each of those.
    """
    m = re.search(r"\b(?:how many|number of|count of)\s+((?:[\w-]+\s*){1,4})", question, re.IGNORECASE)
    if not m:
        return None
    asked = set(words(m.group(1)))
    names = {n: set(words(n.split("_", 1)[1].replace("_", " "))) for n in catalog["views"] if n.startswith(("dim_", "fct_"))}
    named = [n for n, w in names.items() if w and w <= asked]
    if not named:
        return None
    counted = max(named, key=lambda n: len(names[n]))  # "card transactions" is more exact than "card"
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    for select in tree.find_all(exp.Select):
        sources = [s.this for s in [select.args.get("from_") or select.args.get("from")] + (select.args.get("joins") or []) if s is not None]
        used = [s.name for s in sources if isinstance(s, exp.Table)]
        counts = [c for c in select.find_all(exp.Count) if c.find_ancestor(exp.Select) is select]
        if not counts or any(isinstance(c.this, exp.Distinct) for c in counts):
            continue
        for j in catalog["joins"]:
            if j["to"] == counted and j["from"] in used and j["from"] != counted:
                what, rows = counted.split("_", 1)[1].replace("_", " "), j["from"].split("_", 1)[1].replace("_", " ")
                return (f"The question counts {what}, but this query counts rows of mart.{j['from']}, which can have several rows for one of them. "
                        f"Use count(DISTINCT {j['from']}.{j['from_column']}) with mart.{j['from']}, or send the same query again if the question really counts {rows}.")
    return None


def missing_total(query: str, question: str, catalog: dict) -> str | None:
    """The question asks for a total, but the query returns single rows."""
    if not re.search(r"\b(total|sum|overall|altogether|kul)\b", question, re.IGNORECASE):
        return None
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    if tree.find(exp.AggFunc) or tree.find(exp.Group) or "total" in query.lower().split("from")[0].replace(" as total", ""):
        return None
    return "The question asks for a total, but this query lists single rows. Use sum() and GROUP BY the label, or send the same query again if every row already is a total."


def unasked_filter(query: str, question: str, catalog: dict) -> str | None:
    """A WHERE filter on a status or type that nobody asked for, for example only ACTIVE cards when the question was about all cards.

    A value is fine when the question uses its word, or when the description of a view in the query mentions it. Anything else MAY be
    wrong ("turned down" really does mean REJECTED), so the graph asks the model about it once and then accepts its decision.
    """
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    used = [catalog["views"][t.name] for t in tree.find_all(exp.Table) if t.name in catalog["views"]]
    known = {c["name"]: set(c["values"]) for v in used for c in v["columns"] if c.get("values") and c["name"].endswith(("_status", "_type"))}
    notes = " ".join(v["description"] + " " + " ".join(c.get("note") or "" for c in v["columns"]) for v in used)
    asked = set(words(question))
    for where in tree.find_all(exp.Where):
        if where.find_ancestor(exp.Filter):
            continue  # count(*) FILTER (WHERE ...) picks rows for one number, it does not hide rows from the answer
        for cond in where.find_all(exp.EQ, exp.In):
            column = cond.this
            if not isinstance(column, exp.Column) or column.name not in known:
                continue
            values = [e.this for e in (cond.expressions if isinstance(cond, exp.In) else [cond.expression]) if isinstance(e, exp.Literal)]
            extra = [v for v in values if v in known[column.name] and v not in notes and not asked & set(words(v.replace("_", " ")))]
            if extra and len(extra) == len(values):
                return (f"The filter {column.name} = '{extra[0]}' hides rows, and the question does not say '{extra[0].replace('_', ' ').lower()}'. "
                        "If the question means this in other words, send the same query again. If not, remove the filter so that all rows are counted.")
    return None


PERIOD_WORDS = re.compile(
    r"\b(20\d\d|today|yesterday|now|current\w*|latest|newest|recent\w*|last|past|previous|this|since|until|before|after|between|during|so far|"
    r"jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sept?(ember)?|oct(ober)?|nov(ember)?|dec(ember)?|"
    r"aaj|kal|abhi|pichl\w+|guzasht\w+|is (mahine|hafte|saal))\b", re.IGNORECASE)


def unasked_period(query: str, question: str, catalog: dict) -> str | None:
    """A WHERE filter on a date when the question names no period, for example only today's rows when it asked for a total."""
    if PERIOD_WORDS.search(question):
        return None
    try:
        tree = sqlglot.parse_one(query, read="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    dates = {c["name"] for t in tree.find_all(exp.Table) if t.name in catalog["views"] for c in catalog["views"][t.name]["columns"]
             if c["type"] == "date" or c["type"].startswith("timestamp")}
    for where in tree.find_all(exp.Where):
        if where.find_ancestor(exp.Filter):
            continue
        for cond in where.find_all(exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between):
            column = cond.this
            if not isinstance(column, exp.Column) or column.name not in dates or isinstance(cond.args.get("expression"), exp.Column):
                continue
            if isinstance(cond, exp.LTE) and catalog["data_until"] in cond.sql():
                continue  # "up to today" is all the data
            return (f"The filter on {column.name} keeps only part of the data, and the question names no period. "
                    "Remove it and use all the data, unless the notes say that rows of different days must not be added up.")
    return None


def column_hint(message: str, query: str, catalog: dict) -> str:
    """Turns 'column "approved" does not exist' into something a small model can act on."""
    m = re.search(r'column "?(?:\w+\.)?(\w+)"? does not exist(?: in the subquery on mart\.(\w+))?', message)
    if not m:
        return ""
    wrong = m.group(1).lower()
    used = [m.group(2)] if m.group(2) else [n for n in catalog["views"] if re.search(rf"\b{n}\b", query)]
    hint = ""
    for n in used:
        names = [c["name"] for c in catalog["views"][n]["columns"]]
        for c in catalog["views"][n]["columns"]:
            for value in c.get("values", []):
                if value.lower() == wrong:
                    return f" '{value}' is not a column, it is a value of the column {c['name']}. Write {c['name']} = '{value}'."
        # amount_cad -> amount: the same name with a word more or less, otherwise a similar spelling
        close = [c for c in names if set(c.split("_")) < set(wrong.split("_")) or set(wrong.split("_")) < set(c.split("_"))]
        close = close or [c for c in names if "_" in c and c.split("_")[-1] == wrong.split("_")[-1] != "id"]  # product_type -> card_type
        close = close or difflib.get_close_matches(wrong, names, n=2, cutoff=0.75)
        if close:
            hint += f" In mart.{n} use {' or '.join(close[:3])} instead of {wrong}."
    if not hint:
        owners = [n for n, v in catalog["views"].items() if n not in used and any(c["name"] == wrong for c in v["columns"])]
        if owners:
            hint = f" {wrong} is a column of mart.{owners[0]}, not of the views in this query."
    return hint + " " + " ".join(f"mart.{n} has only these columns: {', '.join(c['name'] for c in catalog['views'][n]['columns'])}." for n in used)
