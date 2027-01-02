"""Checks the SQL that the LLM writes for one new column, before it goes into a dbt model.

First the text: one plain expression, only columns that exist, only known functions, only values that occur. Then the data: it runs over
all rows with the read-only login, and must say something new. The messages go back to the LLM, so they say what to do.
"""
import re

import sqlglot
from psycopg import Error, sql
from sqlglot import exp

NAME = re.compile(r"[a-z][a-z0-9_]{2,50}")
# Everything an expression may be made of. A list of what is allowed cannot be surprised by a function nobody thought of.
ALLOWED = (exp.Column, exp.Identifier, exp.Literal, exp.Boolean, exp.Null, exp.Paren, exp.Neg, exp.Not, exp.And, exp.Or, exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE,
           exp.Is, exp.In, exp.Between, exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Case, exp.If, exp.Coalesce, exp.Nullif, exp.Round, exp.Abs, exp.Greatest, exp.Least,
           exp.Cast, exp.DataType, exp.DataTypeParam, exp.Extract, exp.Var, exp.TimestampTrunc, exp.DateTrunc, exp.Interval, exp.Floor, exp.Ceil, exp.DPipe, exp.Upper, exp.Lower)
NOW = (exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentTime, exp.Localtime, exp.Localtimestamp)


def check_text(name: str, text: str, columns: dict[str, dict], taken: set[str]) -> tuple[str | None, str | None]:
    """(clean SQL, None) or (None, what is wrong). columns: {name: {"type", "values": the values that occur, if there are few}}"""
    if not NAME.fullmatch(name):
        return None, "the name must be lower case letters, digits and _"
    if name in taken:
        return None, "the name is already used by another column"
    if re.search(r"[{};]|--|/\*", text):
        return None, "write one SQL expression, without ; or comments"
    try:
        parsed = sqlglot.parse_one(f"SELECT {text}", read="postgres")
    except sqlglot.errors.SqlglotError:
        return None, "this is not valid SQL"
    if not isinstance(parsed, exp.Select) or len(parsed.expressions) != 1 or any(v for k, v in parsed.args.items() if k != "expressions"):
        return None, "write one SQL expression, not a query"
    tree = parsed.expressions[0].unalias()
    if tree.find(*NOW):
        return None, "do not use the current date or time: the result would change every day without new data. Leave this column out"
    dates = any(columns[c.name]["type"].startswith(("date", "timestamp")) for c in tree.find_all(exp.Column) if c.name in columns)
    for node in tree.walk():
        if isinstance(node, exp.Literal) and (re.match(r"(19|20)\d\d-\d\d", node.this) if node.is_string else re.fullmatch(r"(19|20)\d\d", node.this) and dates):
            return None, f"do not write the fixed date {node.this}: it would be wrong next year"
        if isinstance(node, exp.AggFunc | exp.Window):
            return None, "sums, counts and averages over several rows are not possible in a column"
        if not isinstance(node, ALLOWED):
            return None, f"{node.sql(dialect='postgres')[:60]} is not allowed. Use CASE, comparisons, arithmetic, dates and COALESCE"
        if isinstance(node, exp.Column) and (node.table or node.name not in columns):
            return None, f"there is no column {node.sql(dialect='postgres')}"
    if isinstance(tree.unnest(), exp.Column) or not list(tree.find_all(exp.Column)):
        return None, "this only repeats a column or a fixed value"
    for column, literal in _compared(tree):
        values = columns[column].get("values")
        if values and literal not in values:
            return None, f"{column} is never '{literal}'. Its values are: {', '.join(values)}"
    for node in list(tree.find_all(exp.Div)):  # two mistakes that code can repair: x / 0 stops the whole table, 3 / 2 gives 1
        if not isinstance(node.expression.unnest(), exp.Literal | exp.Nullif):
            node.set("expression", exp.Nullif(this=node.expression.unnest(), expression=exp.Literal.number(0)))
        if not isinstance(node.this.unnest(), exp.Cast):
            node.set("this", exp.cast(node.this.copy(), "numeric"))
    return tree.sql(dialect="postgres"), None


def own_choices(text: str) -> list[str]:
    """Limits and group names that the LLM made up, such as 10000 or 'high_risk'. No check can say whether they are right, so a person has to."""
    tree, found = sqlglot.parse_one(text, read="postgres"), []
    for node in tree.find_all(exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between):
        found += [x.this for x in node.find_all(exp.Literal) if not x.is_string and float(x.this) not in (0, 1)]
    for case in tree.find_all(exp.Case):
        found += [x.this for x in [*(i.args.get("true") for i in case.args["ifs"]), case.args.get("default")] if isinstance(x, exp.Literal) and x.is_string]
    return list(dict.fromkeys(found))


def _compared(tree: exp.Expression):
    """(column, text it is compared with) for =, <> and IN, and for CASE column WHEN 'text'."""
    for node in tree.find_all(exp.EQ, exp.NEQ, exp.In, exp.Case):
        if isinstance(node, exp.In):
            left, right = node.this, node.expressions
        elif isinstance(node, exp.Case):
            left, right = node.this, [i.this for i in node.args["ifs"]]
        else:
            left, right = (node.this, [node.expression]) if isinstance(node.this.unnest(), exp.Column) else (node.expression, [node.this])
        if left is not None and isinstance(left.unnest(), exp.Column):
            yield from ((left.unnest().name, r.this) for r in right if isinstance(r, exp.Literal) and r.is_string)


def check_data(conn, query: sql.Composable, text: str, columns: list[str]) -> tuple[str | None, str | None]:
    """(type, None) or (None, what is wrong). query: the warehouse table without the new column."""
    same = sql.SQL(", ").join(sql.SQL("count(*) FILTER (WHERE x::text IS DISTINCT FROM {}::text)").format(sql.Identifier(c)) for c in columns)
    new = sql.SQL("SELECT t.*, ({}) AS x FROM ({}) AS t").format(sql.SQL(text), query)
    try:
        kind, rows, filled, different, *rest = conn.execute(sql.SQL("SELECT min(pg_typeof(x)::text), count(*), count(x), count(DISTINCT x), {} FROM ({}) AS q").format(same, new)).fetchone()
    except Error as e:
        return None, f"the database says: {str(e).splitlines()[0]}"
    if not filled:
        return None, "it is empty in every row"
    if different + (filled < rows) < 2:
        return None, "it has the same value in every row"
    for column, unequal in zip(columns, rest):
        if not unequal:
            return None, f"it is the same as the column {column}"
    return kind, None
