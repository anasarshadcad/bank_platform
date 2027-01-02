"""Compares the values in the finished tables with the views a person wrote by hand in chat_agents/marts/views.sql.

    cd etl_agents
    python -m developer.score              # --missing also lists the columns that were not found

The agents never see the views: their logins cannot open schema `mart`. This script uses the chat team's login to read the views and the
agents' login to read the tables, and compares a fingerprint of every column (rows, filled, sum of the hashes of key and value).
Equal fingerprints mean the same value in every row. So a wrong join or a wrong rate shows, even when the column has the right name.
"""
import json
import os
import sys

from dotenv import dotenv_values
from psycopg import sql

from architect.agent import DESIGN_JSON
from architect.score import VIEWS, read_views
from etl_db import BUILDER, WAREHOUSE, connect, login
from profiler.agent import HERE

# Built from columns the agents may not read, so they cannot be rebuilt
HIDDEN = {"dim_customer.age_band", "dim_account.account_masked", "fct_bill_payments.biller_name"}
CHAT_ENV = HERE.parent / "chat_agents" / ".env"


def columns_of(conn, schema: str, table: str) -> dict[str, str]:
    return dict(conn.execute("SELECT attname::text, format_type(atttypid, NULL) FROM pg_attribute WHERE attrelid = to_regclass(%s) AND attnum > 0 AND NOT attisdropped ORDER BY attnum",
                             (f"{schema}.{table}",)).fetchall())


def fingerprints(conn, schema: str, table: str, key: list[str], dims: list[tuple[str, str, str]] = ()) -> dict[str, tuple]:
    """{column: (rows, filled, sum of hashes)}. The key of the row is part of each hash, so the same values in other rows do not count as equal.
    Numbers are compared without trailing zeros. dims: (column, dimension, its key), to also read the columns that are one join away."""
    sources = [("main", c, kind) for c, kind in columns_of(conn, schema, table).items()]
    query = sql.SQL(" FROM {} AS main").format(sql.Identifier(schema, table))
    for i, (column, dim, dim_key) in enumerate(dims):
        alias = f"{dim}_{i}"
        sources += [(alias, c, kind) for c, kind in columns_of(conn, schema, dim).items()]
        query += sql.SQL(" LEFT JOIN {} AS {} ON main.{} = {}.{}").format(sql.Identifier(schema, dim), sql.Identifier(alias), sql.Identifier(column), sql.Identifier(alias), sql.Identifier(dim_key))
    row_key = sql.SQL(", ").join(sql.SQL("main.{}").format(sql.Identifier(k)) for k in key)
    parts = [sql.SQL("count(*)")]
    for alias, name, kind in sources:
        c = sql.Identifier(alias, name)
        value = sql.SQL("trim_scale({}::numeric)::text").format(c) if kind in ("numeric", "integer", "bigint", "smallint") else sql.SQL("rtrim({}::text)").format(c)
        parts.append(sql.SQL("count({c}), coalesce(sum(hashtextextended(concat_ws('|', {k}, {v}), 0)) FILTER (WHERE {c} IS NOT NULL), 0)").format(c=c, v=value, k=row_key))
    row = conn.execute(sql.SQL("SELECT ") + sql.SQL(", ").join(parts) + query).fetchone() if sources else ()
    return {name if alias == "main" else f"{alias.rsplit('_', 1)[0]}.{name}": (row[0], row[1 + 2 * i], row[2 + 2 * i]) for i, (alias, name, _) in enumerate(sources)}


def compare(view: dict[str, tuple], table: dict[str, tuple]) -> tuple[dict[str, str], list[str]]:
    """({column of the view: column of the table with the same values}, [columns that were not found])"""
    found, missing = {}, []
    for name, mark in view.items():
        same = [c for c, m in table.items() if m == mark]
        if not mark[1]:
            continue  # empty in every row: that proves nothing
        if same:
            found[name] = name if name in same else same[0]
        else:
            missing.append(name)
    return found, missing


def chat_login() -> dict:
    """The read-only login of the chat agents, which sees only the views."""
    if CHAT_ENV.exists():
        return dotenv_values(CHAT_ENV)
    return {**{k: os.getenv(k) for k in ("DB_HOST", "DB_PORT", "DB_NAME")}, "DB_USER": "agent_reader", "DB_PASSWORD": os.getenv("AGENT_DB_PASSWORD")}


def main() -> int:
    design = json.loads(DESIGN_JSON.read_text(encoding="utf-8"))
    models = {m["main"]: m for m in design["models"]}
    by_name = {m["name"]: m for m in design["models"]}
    total = right = matched = near = 0
    with connect(login(BUILDER), autocommit=True) as ours, connect(chat_login(), autocommit=True) as theirs:
        theirs.execute("SET TIME ZONE 'UTC'")
        for view, x in sorted(read_views(VIEWS.read_text(encoding="utf-8")).items()):
            model = models.get(x["main"])
            if not model:
                continue
            if not columns_of(ours, WAREHOUSE, model["name"]):
                print(f"  {view:<28} -> {model['name']:<28} not built")
                continue
            if not set(model["key"]) <= set(columns_of(theirs, "mart", view)):
                print(f"  {view:<28} -> {model['name']:<28} the view does not show the key: not compared")
                continue
            dims = [(k["column"][0], k["to"], by_name[k["to"]]["key"][0]) for k in model["links"]
                    if len(k["column"]) == 1 and k["to"].startswith("dim_") and k["to"] in by_name and columns_of(ours, WAREHOUSE, k["to"])]
            table, wanted = fingerprints(ours, WAREHOUSE, model["name"], model["key"], dims), fingerprints(theirs, "mart", view, model["key"])
            rows, view_rows = next(iter(table.values()))[0], next(iter(wanted.values()))[0]
            if rows != view_rows:
                print(f"  {view:<28} -> {model['name']:<28} {rows:,} rows, the view has {view_rows:,}: not compared")
                continue
            matched += 1
            found, missing = compare({c: m for c, m in wanted.items() if f"{view}.{c}" not in HIDDEN}, table)
            near += sum("." in c for c in found.values())
            total, right = total + len(found) + len(missing), right + len(found)
            print(f"  {view:<28} -> {model['name']:<28} {len(found):>2} of {len(found) + len(missing):>2} columns have the same values")
            if missing and "--missing" in sys.argv:
                print(f"      not found: {', '.join(missing)}")
    print(f"\nviews compared: {matched}\ncolumns with exactly the same values: {right} of {total} ({100 * right / max(total, 1):.0f}%), {near} of them in a dimension one join away")
    return 0


if __name__ == "__main__":
    sys.exit(main())
