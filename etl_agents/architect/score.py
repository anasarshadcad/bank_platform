"""Compares the design with the 30 views a person wrote by hand in chat_agents/marts/views.sql. The Architect never sees them: its
database login cannot open schema `mart`, and nothing in its prompts mentions them.

    cd etl_agents
    python -m architect.score

The views are one good answer, not the only one. So the score says where the two agree, and lists where they differ.
A column counts when it is in the table itself or in a dimension the table links to: that is one join away in a star schema.
"""
import json
import sys

import sqlglot
from sqlglot import exp

from architect.agent import DESIGN_JSON
from profiler.agent import HERE
from source_policy import BLOCKED, SCHEMAS

VIEWS = HERE.parent / "chat_agents" / "marts" / "views.sql"


def read_views(text: str) -> dict[str, dict]:
    """{view: {main: the table it has one row per, columns: {(table, column)} it shows}}. Only plain columns of source tables count."""
    views = {}
    for statement in sqlglot.parse(text, read="postgres"):
        if not isinstance(statement, exp.Create) or statement.kind != "VIEW":
            continue
        name, query = statement.this.name, statement.expression
        if not isinstance(query, exp.Select) or not isinstance(query.args["from_"].this, exp.Table):
            views[name] = {"main": None, "columns": set()}
            continue
        tables = {}
        for source in [query.args["from_"].this, *[j.this for j in query.args.get("joins") or []]]:
            inner = source if isinstance(source, exp.Table) else source.this.find(exp.Table) if isinstance(source, exp.Subquery) else None
            if inner is not None and inner.db:
                tables[source.alias_or_name] = f"{inner.db}.{inner.name}"
        columns = {(tables[c.table], c.name) for e in query.expressions for c in e.find_all(exp.Column) if c.table in tables}
        views[name] = {"main": tables.get(query.args["from_"].this.alias_or_name), "columns": columns}
    return views


def score(design: dict, views: dict) -> dict:
    models = {m["main"]: m for m in design["models"]}
    by_name = {m["name"]: m for m in design["models"]}
    inside = {j["table"]: m for m in design["models"] for j in m["joins"] if j["one_per_parent"]}  # one row per row of the main table: the same thing
    reach = {v: x for v, x in views.items() if x["main"] and x["main"].split(".")[0] in SCHEMAS}
    rows, found = [], 0
    for view, x in sorted(reach.items()):
        model = models.get(x["main"]) or inside.get(x["main"])
        wanted = {(t, c) for t, c in x["columns"] if c not in BLOCKED.get(t, {})}
        near = [model, *(by_name[k["to"]] for k in model["links"] if k["to"] in by_name and k["to"].startswith("dim_"))] if model else []
        have = {(c["source"], c["column"]) for m in near for c in m["columns"]}
        found += model is not None
        rows.append({"view": view, "main": x["main"], "model": model["name"] if model else None, "wanted": len(wanted), "have": len(wanted & have),
                     "missing": sorted(f"{t}.{c}" for t, c in wanted - have)})
    return {"views": len(reach), "found": found, "rows": rows, "extra": sorted(m["name"] for t, m in models.items() if t not in {x["main"] for x in reach.values()}),
            "not_compared": sorted(set(views) - set(reach))}


def main() -> int:
    if not DESIGN_JSON.exists():
        sys.exit("No design yet. Run: python -m architect.agent")
    s = score(json.loads(DESIGN_JSON.read_text(encoding="utf-8")), read_views(VIEWS.read_text(encoding="utf-8")))
    wanted, have = sum(r["wanted"] for r in s["rows"] if r["model"]), sum(r["have"] for r in s["rows"])
    for r in s["rows"]:
        print(f"  {r['view']:<28} {'-> ' + r['model'] if r['model'] else 'NOT IN THE DESIGN':<32} {r['have']:>2} of {r['wanted']:>2} columns")
    print(f"\nhand-written views that the design also has: {s['found']} of {s['views']}")
    print(f"their columns that the design also has:      {have} of {wanted} ({100 * have / max(wanted, 1):.0f}%)")
    print(f"only in the design: {', '.join(s['extra']) or 'nothing'}")
    print(f"not compared (summaries, or built from tables the agents may not read): {', '.join(s['not_compared'])}")
    if "--missing" in sys.argv:
        for r in s["rows"]:
            if r["missing"]:
                print(f"  {r['view']}: {', '.join(r['missing'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
