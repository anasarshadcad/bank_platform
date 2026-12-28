"""Reads the mart views from the database and writes catalog/catalog.json: what each view means, its columns, the values its
category columns can take, the dates it covers, and the joins (each one checked against the data).

    cd chat_agents
    python catalog/build.py          # run again after marts/install.py or after a new backfill
"""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from psycopg import sql

from catalog.semantics import JOINS, SYNONYMS

CATALOG_FILE = Path(__file__).resolve().parent / "catalog.json"
MAX_VALUES = 30  # a text column with more distinct values than this is a label, not a category


def build(conn) -> dict:
    views = {}
    for name, description, columns in conn.execute("""
            SELECT c.relname, obj_description(c.oid, 'pg_class'),
                   json_agg(json_build_object('name', a.attname, 'type', format_type(a.atttypid, a.atttypmod),
                                              'note', col_description(c.oid, a.attnum)) ORDER BY a.attnum)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            WHERE n.nspname = 'mart' AND c.relkind = 'v' GROUP BY c.oid, c.relname ORDER BY c.relname""").fetchall():
        views[name] = {"description": description, "synonyms": SYNONYMS.get(name, ""), "columns": columns}

    missing, unknown = set(views) - set(SYNONYMS), set(SYNONYMS) - set(views)
    if missing or unknown:
        raise RuntimeError(f"catalog/semantics.py does not match the database. No synonyms for {sorted(missing)}, unknown views {sorted(unknown)}")

    for name, v in views.items():
        table = sql.Identifier("mart", name)
        v["rows"] = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0]
        for c in v["columns"]:
            col = sql.Identifier(c["name"])
            if c["type"].startswith(("character", "text")):
                found = conn.execute(sql.SQL("SELECT DISTINCT {c}::text FROM {t} WHERE {c} IS NOT NULL LIMIT {n}")
                                     .format(c=col, t=table, n=sql.Literal(MAX_VALUES + 1))).fetchall()
                if len(found) <= MAX_VALUES:
                    c["values"] = sorted(r[0] for r in found)
            elif c["type"] == "date":
                lo, hi = conn.execute(sql.SQL("SELECT min({c}), max({c}) FROM {t}").format(c=col, t=table)).fetchone()
                c["range"] = [str(lo), str(hi)] if lo else None

    joins, problems = [], []
    for many, mc, one, oc in JOINS:
        ids = {"m": sql.Identifier("mart", many), "mc": sql.Identifier(mc), "o": sql.Identifier("mart", one), "oc": sql.Identifier(oc)}
        dup = conn.execute(sql.SQL("SELECT count({oc}) - count(DISTINCT {oc}) FROM {o}").format(**ids)).fetchone()[0]
        orphans = conn.execute(sql.SQL("SELECT count(*) FROM (SELECT DISTINCT {mc} AS k FROM {m} WHERE {mc} IS NOT NULL) x "
                                       "WHERE NOT EXISTS (SELECT 1 FROM {o} o WHERE o.{oc} = x.k)").format(**ids)).fetchone()[0]
        if dup or orphans:
            problems.append(f"{many}.{mc} -> {one}.{oc}: {dup} duplicate keys, {orphans} keys without a match")
        joins.append({"from": many, "from_column": mc, "to": one, "to_column": oc})

    # the simulator may be stopped, so "today" for the agents is the last day that has data
    data_until = conn.execute("SELECT max(summary_date) FROM mart.daily_summary").fetchone()[0]
    return {"built_on": str(date.today()), "data_until": str(data_until), "views": views, "joins": joins, "join_problems": problems}


def save(catalog: dict):
    CATALOG_FILE.write_text(json.dumps(catalog, indent=1, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    from db import pool
    pool.open()
    try:
        with pool.connection() as conn:
            catalog = build(conn)
    finally:
        pool.close()
    save(catalog)
    views = catalog["views"].values()
    print(f"wrote {CATALOG_FILE}")
    print(f"views: {len(views)}   columns: {sum(len(v['columns']) for v in views)}   "
          f"columns with known values: {sum('values' in c for v in views for c in v['columns'])}   data until: {catalog['data_until']}")
    print(f"joins checked: {len(catalog['joins'])}   problems: {len(catalog['join_problems'])}")
    for p in catalog["join_problems"]:
        print(f"  PROBLEM {p}")
    return 1 if catalog["join_problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
