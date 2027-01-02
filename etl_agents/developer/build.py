"""Turns the approved design into a dbt project, and runs dbt. No LLM here: the joins come from the design, the new columns were checked before.

    cd etl_agents
    python -m developer.build        # build the tables again, for example after the bank got new data
"""
import json
import os
import re
import shutil
import subprocess
import sys

import jinja2
import yaml

from etl_db import BUILDER, WAREHOUSE, connect, login
from profiler.agent import HERE

PROJECT = HERE / "dbt_project"
MADE_BY = "Written by the dbt Developer agent from the approved design. Do not edit by hand: the next run overwrites it."
# Words that PostgreSQL does not accept as a column name without quotes
RESERVED = set("all and any array as asc both case cast check collate column constraint create default desc distinct do else end except false fetch for foreign from grant group "
               "having in initially intersect into leading limit not null offset on only or order placing primary references returning select some symmetric table then to "
               "trailing true union unique user using variadic when where window with".split())

PROJECT_YML = {"name": "bank_warehouse", "version": "1.0.0", "profile": "bank_warehouse", "flags": {"send_anonymous_usage_stats": False}}
PROFILES_YML = {"bank_warehouse": {"target": "dev", "outputs": {"dev": {
    "type": "postgres", "host": "{{ env_var('DW_HOST') }}", "port": "{{ env_var('DW_PORT') | int }}", "dbname": "{{ env_var('DW_NAME') }}",
    "user": BUILDER, "password": "{{ env_var('DW_PASSWORD') }}", "schema": WAREHOUSE, "threads": 4}}}}

TO_CAD = """{# Money in Canadian dollars: the rate of that day, else the last one before it, else the first one known. Without a day: the latest rate. #}
{% macro to_cad(amount, currency, day=none) -%}
round({{ amount }} * case when {{ currency }} = 'CAD' then 1 else coalesce(
        (select r.rate from {{ source('ref', 'fx_rate') }} as r where r.from_currency_code = {{ currency }} and r.to_currency_code = 'CAD'
         {%- if day %} and r.rate_date <= {{ day }}{% endif %} order by r.rate_date desc limit 1),
        (select r.rate from {{ source('ref', 'fx_rate') }} as r where r.from_currency_code = {{ currency }} and r.to_currency_code = 'CAD' order by r.rate_date limit 1)) end, 2)
{%- endmacro %}
"""
UNIQUE_KEY = """{# One row per key, and no key is empty. Also for keys of several columns. #}
{% test unique_key(model, columns) %}
select {{ columns | join(', ') }}, count(*) as rows_with_this_key
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1 or {% for c in columns %}{{ c }} is null{% if not loop.last %} or {% endif %}{% endfor %}
{% endtest %}
"""
ADDS_UP = """{# A summary has to count every row of the table it was made from. #}
{% test adds_up(model, of, day) %}
select * from (select (select sum(row_count) from {{ model }}) as in_summary, (select count({{ day }}) from {{ of }}) as in_table) as t
where in_summary is distinct from in_table
{% endtest %}
"""


def quote(name: str) -> str:
    return name if re.fullmatch(r"[a-z_][a-z0-9_]*", name) and name not in RESERVED else '"' + name.replace('"', '""') + '"'


def text(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def comment(value: str) -> str:
    """LLM text inside a model: one line, and nothing that dbt would run."""
    return re.sub(r"[{}]", "", " ".join(value.split()))


def source(table: str) -> str:
    schema, name = table.split(".")
    return "{{ source('%s', '%s') }}" % (schema, name)


def table_sql(model: dict, extra: dict) -> str:
    """A dimension or a fact: the joins of the design, then the new columns on top of it."""
    lines = [f"        {j_alias(c)}.{quote(c['column'])}" + (f" as {quote(c['name'])}" if c["name"] != c["column"] else "") for c in model["columns"]]
    if extra.get("currency"):
        lines.append(f"        account_currency.currency_code as {quote(extra['currency']['name'])}")
    joins = [f"    from {source(model['main'])} as main"]
    for j in model["joins"]:
        on = [f"{quote(j['left'])}.{quote(a)} = {quote(j['alias'])}.{quote(b)}" for a, b in j["on"]] + [f"{quote(j['alias'])}.{quote(c)}::text {op} {text(v)}" for c, op, v in j["where"]]
        joins.append(f"    left join {source(j['table'])} as {quote(j['alias'])}\n        on " + "\n        and ".join(on))
    if extra.get("currency"):
        c = extra["currency"]
        joins.append(f"    left join {source(c['table'])} as account_currency\n        on main.{quote(c['column'])} = account_currency.{quote(c['key'])}")
    day = extra.get("day")
    money = [f"    {{{{ to_cad({quote(m['column'])!r}, {quote(m['currency'])!r}" + (f", {day_sql(model, day)!r}" if day else "") + f") }}}} as {quote(m['name'])}" for m in extra.get("money", [])]
    new = [f"    -- {comment(d['description'])}\n    {d['sql']} as {quote(d['name'])}" for d in extra.get("derived", [])]
    indexes = [{"columns": model["key"], "unique": True}] + ([{"columns": [day]}] if day and [day] != model["key"] else [])
    steps = [["design", "    select\n" + ",\n".join(lines) + "\n" + "\n".join(joins)]]
    if money:
        steps.append(["in_cad", "    select\n" + ",\n".join("    " + x for x in ["    design.*", *money]) + "\n    from design"])
    last = steps[-1][0]
    return "\n".join([f"-- {MADE_BY}", "{{ config(indexes=%s) }}" % json.dumps(indexes).replace("true", "True"), "",
                      "with " + ",\n\n".join(f"{name} as (\n{body}\n)" for name, body in steps), "", "select", ",\n".join([f"    {last}.*", *new]), f"from {last}", ""])


def plain_sql(text_of_model: str, refs: dict[str, str] | None = None) -> str:
    """The same SQL without dbt, so that a check runs exactly what dbt will run."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.globals.update(source=lambda schema, table: f"{schema}.{table}", config=lambda **_: "", ref=lambda name: f"(\n{(refs or {})[name]}\n) as {name}")
    return env.from_string(TO_CAD + text_of_model).render()


def j_alias(column: dict) -> str:
    return quote(column["from"])


def day_sql(model: dict, day: str) -> str:
    """The day of an event, also when the column holds a moment. The logins work in UTC."""
    kind = next(c["type"] for c in model["columns"] if c["name"] == day)
    return quote(day) if kind == "date" else f"{quote(day)}::date"


def summary_sql(summary: dict, model: dict) -> str:
    """One row per day (and group) of a fact table."""
    day = day_sql(model, summary["day"])
    groups = [quote(g) for g in summary["group_by"]]
    lines = [f"    {day} as summary_date", *[f"    {g}" for g in groups], "    count(*) as row_count"]
    for m in summary["measures"]:
        column = "*" if m["column"] == "rows" else quote(m["column"])
        call = {"count": f"count({column})", "count_distinct": f"count(distinct {column})", "sum": f"sum({column})", "average": f"avg({column})"}[m["function"]]
        only = f" filter (where {quote(m['only'][0])}::text = {text(m['only'][1])})" if m["only"] else ""
        call = f"coalesce({call}{only}, 0)" if m["function"] == "sum" else f"round({call}{only}, 2)" if m["function"] == "average" else call + only
        lines.append(f"    -- {comment(m['description'])}\n    {call} as {quote(m['name'])}")
    by = ", ".join(str(i + 1) for i in range(1 + len(groups)))
    return "\n".join([f"-- {MADE_BY}", "{{ config(indexes=[{'columns': ['summary_date']}]) }}", "", "select", ",\n".join(lines), "from {{ ref('%s') }}" % summary["of"],
                      f"where {quote(summary['day'])} is not null", f"group by {by}", ""])


def tests_of(model: dict, names: set, keys: dict) -> dict:
    """{column: [dbt tests]}: a link must lead to a row that exists."""
    tests = {}
    have = {c["name"] for c in model["columns"]}
    for k in model["links"]:
        if len(k["column"]) == 1 and k["column"][0] in have and k["to"] in names and len(keys[k["to"]]) == 1:
            tests.setdefault(k["column"][0], []).append({"relationships": {"arguments": {"to": f"ref('{k['to']}')", "field": keys[k["to"]][0]}}})
    return tests


def write(design: dict, extras: dict, summaries: list[dict]) -> int:
    """Writes the whole project. Returns the number of models."""
    for folder in ("models", "macros", "tests"):
        shutil.rmtree(PROJECT / folder, ignore_errors=True)
    models = {m["name"]: m for m in design["models"]}
    keys = {n: m["key"] for n, m in models.items()}
    files = {"dbt_project.yml": _yaml({**PROJECT_YML, "models": {"bank_warehouse": {"+materialized": "table"}}}), "profiles.yml": _yaml(PROFILES_YML),
             "macros/to_cad.sql": TO_CAD, "tests/generic/unique_key.sql": UNIQUE_KEY, "tests/generic/adds_up.sql": ADDS_UP}
    tables = {"ref.fx_rate"} | {m["main"] for m in models.values()} | {j["table"] for m in models.values() for j in m["joins"]} | {e["currency"]["table"] for e in extras.values() if e.get("currency")}
    files["models/sources.yml"] = _yaml({"version": 2, "sources": [{"name": s, "tables": [{"name": t.split(".")[1]} for t in sorted(tables) if t.startswith(s + ".")]}
                                                                   for s in sorted({t.split(".")[0] for t in tables})]})
    docs = []
    for name, m in models.items():
        extra = extras.get(m["main"], {})
        files[f"models/{'dimensions' if m['kind'] == 'dimension' else 'facts'}/{name}.sql"] = table_sql(m, extra)
        tests = tests_of(m, set(models), keys)
        columns = [{"name": c["name"], **({"data_tests": tests[c["name"]]} if c["name"] in tests else {})} for c in m["columns"]]
        columns += [{"name": c["name"], "description": comment(c["description"])} for c in [*extra.get("money", []), *extra.get("derived", [])]]
        docs.append({"name": name, "description": comment(f"{m['description']} {m['grain']}"), "data_tests": [{"unique_key": {"arguments": {"columns": m["key"]}}}], "columns": columns})
    for s in summaries:
        files[f"models/summaries/{s['name']}.sql"] = summary_sql(s, models[s["of"]])
        docs.append({"name": s["name"], "description": comment(s["description"]),
                     "data_tests": [{"adds_up": {"arguments": {"of": f"ref('{s['of']}')", "day": s["day"]}}}],
                     "columns": [{"name": m["name"], "description": comment(m["description"])} for m in s["measures"]]})
    files["models/models.yml"] = _yaml({"version": 2, "models": docs})
    for path, content in files.items():
        (PROJECT / path).parent.mkdir(parents=True, exist_ok=True)
        (PROJECT / path).write_text(content, encoding="utf-8", newline="\n")
    return len(models) + len(summaries)


def _yaml(data: dict) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=160)


# ---------- running dbt ----------
def dbt(command: str, *options: str) -> list[dict]:
    """Runs `dbt run` or `dbt test`. Returns [{name, ok, seconds, message}]."""
    env = login(BUILDER)
    if not env.get("DB_PASSWORD"):
        sys.exit("No login that may build tables. Run: python install.py")
    results = PROJECT / "target" / "run_results.json"
    results.unlink(missing_ok=True)
    done = subprocess.run([sys.executable, "-m", "dbt.cli.main", "--quiet", command, "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT), *options], capture_output=True, text=True,
                          cwd=PROJECT, env={**os.environ, "DW_HOST": env.get("DB_HOST") or "localhost", "DW_PORT": env.get("DB_PORT") or "5432", "DW_NAME": env["DB_NAME"],
                                            "DW_PASSWORD": env["DB_PASSWORD"]})
    if not results.exists():
        sys.exit(f"dbt could not start:\n{(done.stdout + done.stderr)[-3000:]}")
    return [{"name": r["unique_id"].split(".")[2], "ok": r["status"] in ("success", "pass"), "seconds": round(r["execution_time"], 1), "message": " ".join((r["message"] or "").split())}
            for r in json.loads(results.read_text(encoding="utf-8"))["results"]]


def row_problems(design: dict) -> list[str]:
    """Every dimension and fact must have exactly the rows of the table it is built from."""
    problems = []
    with connect(login(BUILDER), autocommit=True) as conn:
        for m in design["models"]:
            try:
                built = conn.execute(f"SELECT count(*) FROM {WAREHOUSE}.{m['name']}").fetchone()[0]
            except Exception:
                continue  # it was not built, dbt has said why
            rows = conn.execute(f"SELECT count(*) FROM {m['main']}").fetchone()[0]
            if built != rows:
                problems.append(f"{m['name']} has {built:,} rows, {m['main']} has {rows:,}. If the simulator is running, stop it and build again")
    return problems


def build(design: dict) -> dict:
    ran = dbt("run")
    print(f"  dbt run:  {sum(r['ok'] for r in ran)} of {len(ran)} tables built", flush=True)
    tested = dbt("test")
    print(f"  dbt test: {sum(r['ok'] for r in tested)} of {len(tested)} tests passed", flush=True)
    problems = [f"{r['name']}: {r['message']}" for r in [*ran, *tested] if not r["ok"]] + row_problems(design)
    with connect(login(BUILDER), autocommit=True) as conn:
        old = sorted({r[0] for r in conn.execute("SELECT tablename::text FROM pg_tables WHERE schemaname = %s", (WAREHOUSE,))} - {r["name"] for r in ran})
    if old:
        print(f"  left from an earlier run, not part of the project any more: {', '.join(old)}", flush=True)
    return {"tables": len(ran), "tests": len(tested), "seconds": round(sum(r["seconds"] for r in ran), 1), "problems": problems}


def main() -> int:
    from developer.agent import approved_design  # here, because agent.py needs this module
    result = build(approved_design())
    for p in result["problems"]:
        print(f"  PROBLEM {p}")
    print("FAILED" if result["problems"] else "PASSED")
    return 1 if result["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
