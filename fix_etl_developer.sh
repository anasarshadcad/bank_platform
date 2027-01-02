#!/usr/bin/env bash
# Step 24, corrections for the dbt Developer. Run it inside the bank_platform folder. Safe to run again.
# It writes the files listed below and touches nothing else. .env files are not read or changed.
set -euo pipefail
if [ ! -f etl_agents/developer/agent.py ]; then echo "This is not the bank_platform folder. First: cd /mnt/c/Anas/bank_sim/bank_platform"; exit 1; fi
mkdir -p "$(dirname "etl_agents/developer/graph.py")"
cat > 'etl_agents/developer/graph.py' <<'END_OF_FILE'
"""The dbt Developer: adds what analysts need to the approved tables, and writes everything as a dbt project.

    write_columns -> check_columns -> choose_summaries -> write_summary -> check_summary -> write_project -> build
         ^________________|                                     ^________________|

A LangGraph workflow with a checkpoint file, so a stopped run goes on where it was. The LLM writes SQL for new columns and plans the
summary tables. Code checks each answer against the real data and sends it back once with the reason. What is still wrong is left out.
"""
import re
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from psycopg import Error, sql
from pydantic import BaseModel, create_model

from developer import build as project
from developer.expressions import check_data, check_text
from etl_db import connect
from profiler import agent as profiler
from profiler.agent import llm

COLUMNS_SYSTEM = """You are a dbt developer at a Canadian retail bank. You add new columns to one warehouse table, so that analysts do not have to write the same SQL again and again.

Give 0 to 3 new columns. Each one is calculated from other columns of the same row:
- name: short, lower case with _
- sql: one PostgreSQL expression. No SELECT, no sums over rows, no current date.
- description: one sentence for analysts: what it says and how it is calculated.

Useful kinds: the time between two dates, a yes/no flag for a condition people often filter by, a group for a number (small, medium, large), a share of one amount in another.
A column marked "from ..." comes from another table and describes that other thing, not the row itself. Do not calculate with dates of two different things.
Only columns that a bank would really put in a report. Do not repeat or rename a column that exists, and do not convert currencies. If nothing useful is missing, give an empty list."""

SUMMARIES_SYSTEM = """You are a dbt developer at a Canadian retail bank. Dashboards need small daily summary tables, because the big tables are slow to read.

Choose the 4 to 8 tables below whose daily numbers the managers of the bank would look at most often. Together they should cover the different parts of the bank: money, cards, loans, risk."""

SUMMARY_SYSTEM = """You are a dbt developer at a Canadian retail bank. You plan one summary table with one row per day, made from one big table. The number of rows per day is always included.

- group_by: 0 to 2 columns that the daily numbers are split by. Choose the ones people compare in charts.
- measures: 1 to 4 numbers per day. Each has a function (sum, average, count or count_distinct), a column, and a filter ("all rows", or one condition).

Count and sum only what really happened: use a filter to leave out failed or declined rows, unless the measure is about them. Every measure must say something different."""

RATE = ("rate", "ratio", "percent", "pct", "score", "limit", "share", "threshold", "latitude", "longitude", "number", "days", "hours", "seconds", "year", "month", "age")  # adding these up means nothing
MAX_GROUPS = 12  # values of a column that a summary may be split by


class NewColumn(BaseModel):
    name: str
    sql: str
    description: str


class NewColumns(BaseModel):
    columns: list[NewColumn]


class State(TypedDict, total=False):
    design: dict
    todo: list          # main tables that still need their columns
    extras: dict        # {main table: {day, currency, money, derived}}
    draft: list         # what the LLM wrote for the first table of todo
    complaints: list    # [{name, sql, problem}] for the second try
    rejected: list      # what was left out, with the reason
    to_sum: list        # main tables that still need their summary
    draft_summary: dict
    summaries: list
    result: dict
    usage: list


def remember(state: State, usage, table: str | None) -> list:
    return [*state.get("usage", []), {"model": usage.model, "input": usage.input_tokens, "output": usage.output_tokens, "seconds": usage.seconds, "cost": usage.cost, "table": table}]


# ---------- what code decides ----------
def _profile_of(column: dict, profiles: dict) -> dict:
    return next(c for c in profiles[column["source"]]["columns"] if c["name"] == column["column"])


def find_day(model: dict, profiles: dict) -> str | None:
    """The day on which a fact happened: a date of the main table that is never empty. Dates come before moments, and the order of the table decides."""
    if model["kind"] != "fact":
        return None
    dates = [c for c in model["columns"] if c["from"] == "main" and c["type"].startswith(("date", "timestamp")) and not _profile_of(c, profiles)["empty"]]
    dates.sort(key=lambda c: (c["type"] != "date", any(w in c["name"] for w in ("deadline", "scheduled", "effective", "start"))))
    return dates[0]["name"] if dates else None


def find_money(model: dict, profiles: dict) -> tuple[dict | None, list[dict]]:
    """(where the currency comes from, the amounts to convert). A sum over CAD and USD is wrong and looks right, so this is not left to the LLM."""
    main, have = profiles[model["main"]], {c["name"]: c for c in model["columns"]}
    amounts = [c["name"] for c in model["columns"] if c["from"] == "main" and c["type"] == "numeric(18,2)"]
    foreign = {c["name"] for c in main["columns"] if c["name"].endswith("currency_code") and set(c.get("values", ["?"])) != {"CAD"}}
    currency, money = None, []
    if not any(c["name"].endswith("currency_code") for c in main["columns"]):  # a daily balance is in the currency of its account
        # Only next to the account itself: the amount of an alert or a credit limit in another part of the bank need not be in that currency
        for k in main["links"] if model["main"].split(".")[0] == "acct" else []:
            parent = profiles.get(k["to"])
            code = next((c for c in parent["columns"] if c["name"] == "currency_code"), None) if parent else None
            if code and len(k["columns"]) == 1 and k["to_columns"] == parent["primary_key"] and set(code.get("values", ["?"])) != {"CAD"} and k["to"].split(".")[1] == "account" and "currency_code" not in have:
                currency = {"name": "currency_code", "table": k["to"], "column": k["columns"][0], "key": k["to_columns"][0]}
                break
    for a in amounts:
        own = f"{a.rsplit('_', 1)[0]}_currency_code"
        code = own if own in {c["name"] for c in main["columns"]} else "currency_code"
        if (currency or (code in foreign and code in have)) and f"{a}_cad" not in have:
            money.append({"name": f"{a}_cad", "column": a, "currency": code, "description": f"{a} in Canadian dollars. Use this one for sums: {a} itself is in the currency of {code}."})
    return (currency if money else None), money


def known_columns(model: dict, extra: dict, profiles: dict) -> dict[str, dict]:
    """{column of the finished table: {type, values, source}}"""
    known = {}
    for c in model["columns"]:
        p = _profile_of(c, profiles)
        known[c["name"]] = {"type": c["type"], "values": p.get("values"), "main": c["from"] == "main", "source": None if c["from"] == "main" else c["source"], "min": p.get("min"), "max": p.get("max"), "distinct": p["distinct"],
                            "empty": p["empty"] == profiles[c["source"]]["rows"]}
    if extra.get("currency"):
        known["currency_code"] = {"type": "character(3)", "values": None, "main": False, "distinct": 2, "empty": False}
    known.update({m["name"]: {"type": "numeric", "values": None, "main": True, "distinct": 99, "empty": False} for m in extra.get("money", [])})
    known.update({d["name"]: {"type": d["type"], "values": d.get("values"), "main": True, "distinct": 99, "empty": False} for d in extra.get("derived", [])})
    return known


def usable_columns(model: dict, extra: dict, profiles: dict) -> dict[str, dict]:
    """What a new column may be made of. Not another new column, and not an amount in mixed currencies: "above 10,000" would mean two things."""
    mixed = {m["column"] for m in extra["money"]}
    return {n: c for n, c in known_columns(model, {**extra, "derived": []}, profiles).items() if n not in mixed}


def prepare(state: State) -> State:
    profiles, extras = profiler.load(), {}
    for m in state["design"]["models"]:
        currency, money = find_money(m, profiles)
        extras[m["main"]] = {"day": find_day(m, profiles), "currency": currency, "money": money, "derived": []}
    return {"todo": [m["main"] for m in state["design"]["models"]], "extras": extras, "complaints": [], "rejected": [], "summaries": [], "usage": []}


def model_of(state: State, table: str) -> dict:
    return next(m for m in state["design"]["models"] if m["main"] == table)


# ---------- new columns ----------
def columns_prompt(model: dict, known: dict) -> str:
    keys = set(model["key"]) | {c for k in model["links"] for c in k["column"]}
    lines = [f"Table {model['name']}: {model['description']} {model['grain']}", "", "Its columns:"]
    for name, c in known.items():
        if c["empty"] or name in keys:
            continue
        note = f": {', '.join(c['values'][:10])}" if c.get("values") else f": {c['min']} to {c['max']}" if c.get("min") is not None else ""
        lines.append(f"- {name} ({c['type'].split('(')[0]}" + (f", from {c['source']}" if c.get("source") else "") + f"){note}")
    return "\n".join(lines)


def write_columns(state: State) -> State:
    table = state["todo"][0]
    model = model_of(state, table)
    prompt = columns_prompt(model, usable_columns(model, state["extras"][table], profiler.load()))
    if state["complaints"]:
        prompt += "\n\nThese new columns could not be used. Repair them, or leave them out. Give only the repaired ones:\n" + "\n".join(
            f"- {c['name']} = {c['sql']}\n  Problem: {c['problem']}" for c in state["complaints"])
    answer, usage = llm.ask(COLUMNS_SYSTEM, prompt, NewColumns, retry=bool(state["complaints"]), name="write_columns")
    return {"draft": [c.model_dump() for c in answer.columns[:3]], "usage": remember(state, usage, table)}


def check_columns(state: State) -> State:
    table, profiles = state["todo"][0], profiler.load()
    model, extra = model_of(state, table), state["extras"][table]
    known, derived, wrong = known_columns(model, extra, profiles), list(extra["derived"]), []
    usable = usable_columns(model, extra, profiles)
    query = sql.SQL(project.plain_sql(project.table_sql(model, {**extra, "derived": []})))
    with connect(autocommit=True) as conn:
        for c in state["draft"]:
            if c["name"] in {d["name"] for d in derived} or state["complaints"] and c["name"] not in {x["name"] for x in state["complaints"]}:
                continue  # the second try is only for repairs: not for what was accepted already, and not for more ideas
            clean, problem = check_text(c["name"], c["sql"], usable, set(known))
            kind = None
            if clean:
                kind, problem = check_data(conn, query, clean, [n for n in known if n not in {d['name'] for d in extra['derived']}])
            if problem:
                wrong.append({"name": c["name"], "sql": c["sql"], "problem": problem})
                continue
            column = {"name": c["name"], "sql": clean, "description": c["description"].strip(), "type": kind}
            if kind in ("boolean", "text"):
                values = conn.execute(sql.SQL("SELECT array_agg(DISTINCT ({})::text) FROM ({}) AS t").format(sql.SQL(clean), query)).fetchone()[0]
                values = [v for v in values if v is not None]
                column["values"] = values if len(values) <= MAX_GROUPS else None
            derived.append(column)
    extras = {**state["extras"], table: {**extra, "derived": derived}}
    if wrong and not state["complaints"]:
        return {"extras": extras, "complaints": wrong, "draft": []}
    return {"extras": extras, "complaints": [], "draft": [], "todo": state["todo"][1:], "rejected": [*state["rejected"], *({"table": model["name"], **w} for w in wrong)]}


# ---------- summary tables ----------
def choose_summaries(state: State) -> State:
    profiles = profiler.load()
    facts = [m for m in state["design"]["models"] if m["kind"] == "fact" and state["extras"][m["main"]]["day"] and profiles[m["main"]]["rows"] >= 100]
    if not facts:
        return {"to_sum": []}
    names = [m["name"] for m in facts]
    form = create_model("Choice", tables=(list[Literal[tuple(names)]], ...))
    prompt = "\n".join(f"- {m['name']} ({profiles[m['main']]['rows']:,} rows): {m['description']}" for m in facts)
    answer, usage = llm.ask(SUMMARIES_SYSTEM, prompt, form, name="choose_summaries")
    chosen = list(dict.fromkeys(answer.tables))[:8]
    return {"to_sum": [m["main"] for m in facts if m["name"] in chosen], "usage": remember(state, usage, None)}


def summary_choices(model: dict, extra: dict, profiles: dict) -> dict:
    """What a summary of this table may use. Only numbers of the table itself can be added up: a loan amount next to each payment would be counted many times."""
    known = known_columns(model, extra, profiles)
    keys = [c for c in dict.fromkeys([*model["key"], *(c for k in model["links"] for c in k["column"])]) if c.endswith("_id")]
    groups = {n: c["values"] for n, c in known.items() if c.get("values") and 1 < len(c["values"]) <= MAX_GROUPS}
    converted = {m["column"] for m in extra["money"]}
    numbers = [n for n, c in known.items() if c["type"].split("(")[0] in ("numeric", "integer", "bigint", "smallint", "double precision") and n not in converted and not n.endswith("_id")]
    return {"group_by": list(groups), "columns": ["rows", *numbers, *keys], "numbers": numbers, "filters": {f"{n} = {v}": [n, v] for n, vs in groups.items() for v in vs},
            "sums": [n for n in numbers if known[n]["main"] and not set(n.split("_")) & set(RATE)
                     and ("balance" not in n or profiles[model["main"]]["role"] == "snapshot")]}


def summary_form(choices: dict) -> type[BaseModel]:
    measure = create_model("Measure", function=(Literal["sum", "average", "count", "count_distinct"], ...), column=(Literal[tuple(choices["columns"])], ...),
                           filter=(Literal[("all rows", *choices["filters"])], ...))
    groups = {"group_by": (list[Literal[tuple(choices["group_by"])]], ...)} if choices["group_by"] else {}  # nothing to split by: then it is not even asked
    return create_model("Summary", **groups, measures=(list[measure], ...))


def write_summary(state: State) -> State:
    table, profiles = state["to_sum"][0], profiler.load()
    model, extra = model_of(state, table), state["extras"][table]
    choices = summary_choices(model, extra, profiles)
    known = known_columns(model, extra, profiles)
    prompt = "\n".join([f"The big table {model['name']}: {model['description']} {model['grain']} The day is {extra['day']}.", "", "Can be used in group_by and in filters:",
                        *[f"- {g}: {', '.join(known[g]['values'])}" for g in choices["group_by"]], "", f"Can be added up (sum) or averaged: {', '.join(choices['sums']) or 'nothing'}",
                        f"Can only be averaged: {', '.join(n for n in choices['numbers'] if n not in choices['sums']) or 'nothing'}", "For count use the column rows. For count_distinct use a column that ends in _id."])
    if state["complaints"]:
        prompt += "\n\nYour earlier plan had these problems. Fix them and give the whole plan again:\n- " + "\n- ".join(f"{c['name']}: {c['problem']}" for c in state["complaints"])
    answer, usage = llm.ask(SUMMARY_SYSTEM, prompt, summary_form(choices), retry=bool(state["complaints"]), name="write_summary")
    return {"draft_summary": answer.model_dump(), "usage": remember(state, usage, table)}


def name_of(function: str, column: str, only: list | None, taken: set) -> str:
    """The name says exactly what is counted. The LLM does not choose it: it once called the total of all transactions "fee revenue"."""
    base = {"count": "count", "sum": f"total_{column.removeprefix('total_')}", "average": f"avg_{column}", "count_distinct": f"distinct_{column.removesuffix('_id')}"}[function]
    if not only:
        return base
    value = re.sub(r"[^a-z0-9]+", "_", only[1].lower()).strip("_")
    value = only[0].removeprefix("is_") if value == "true" else f"not_{only[0].removeprefix('is_')}" if value == "false" else value
    value = f"{only[0]}_{value}" if value in ("yes", "no") or value.isdigit() or f"{base}_{value}" in taken else value
    return f"{base}_{value}"[:60]


def meaning_of(function: str, column: str, only: list | None) -> str:
    what = {"count": "Number of rows", "sum": f"Sum of {column}", "average": f"Average of {column}", "count_distinct": f"Number of different {column}"}[function]
    return f"{what}, only where {only[0]} is {only[1]}." if only else f"{what}."


def summary_problems(draft: dict, choices: dict) -> tuple[list[dict], list[dict]]:
    """(the measures that are right, with their names; what is wrong with the others)"""
    good, wrong, seen = [], [], {("count", "rows", "all rows")}
    for m in draft["measures"][:6]:
        function, column, only = m["function"], m["column"], m["filter"]
        if function == "count" or function == "sum" and (column == "rows" or column.endswith("_id")):
            function, column = "count", "rows"  # small models like to count a status, or to "sum" the number of an event. Both mean: count the rows
        if (function, column, only) in seen:
            continue  # the number of rows is included anyway, and the same number twice helps nobody
        problem = None
        if function == "sum" and column not in choices["sums"]:
            problem = f"{column} must not be added up" + (f". These can: {', '.join(choices['sums'])}" if choices["sums"] else "")
        elif function == "average" and column not in choices["numbers"]:
            problem = f"there is no average of {column}"
        elif function == "count_distinct" and not column.endswith("_id"):
            problem = "count_distinct needs a column that ends in _id"
        elif only != "all rows" and choices["filters"][only][0] in draft["group_by"]:
            problem = f"the table is already split by {choices['filters'][only][0]}: use another filter, or do not group by it"
        if problem:
            wrong.append({"name": f"{function} of {column}", "sql": only, "problem": problem})
            continue
        seen.add((function, column, only))
        condition = choices["filters"].get(only)
        good.append({"name": name_of(function, column, condition, {g["name"] for g in good}), "function": function, "column": column, "only": condition, "description": meaning_of(function, column, condition)})
    return good, wrong


def split_in_and_out(draft: dict, choices: dict) -> list[str]:
    """Money in plus money out is not a number anybody needs, and it looks like one. So a sum is always split by the direction, if the table has one."""
    directions = [c for c in choices["group_by"] if {"CREDIT", "DEBIT"} <= {v for n, v in choices["filters"].values() if n == c}]
    filtered = {choices["filters"][m["filter"]][0] for m in draft["measures"] if m["filter"] in choices["filters"]}
    # A number of posted rows, split by posted or not, is empty in half of the rows. The filter stays and the split goes
    groups = [g for g in dict.fromkeys(draft.get("group_by", [])) if g in choices["group_by"] and g not in filtered][:2]
    if directions and not set(directions) & set(groups) and any(m["function"] == "sum" and choices["filters"].get(m["filter"], [None])[0] not in directions for m in draft["measures"]):
        return [directions[0], *groups[:1]]
    return groups


def try_summary(model: dict, extra: dict, summary: dict) -> str | None:
    """Runs the summary on the real data before dbt does. One that fails is left out, so that it cannot break the whole build."""
    query = project.plain_sql(project.summary_sql(summary, model), refs={model["name"]: project.plain_sql(project.table_sql(model, extra))})
    try:
        with connect(autocommit=True) as conn:
            conn.execute(sql.SQL("SELECT * FROM ({}) AS t LIMIT 1").format(sql.SQL(query)))
    except Error as e:
        return f"the database says: {str(e).splitlines()[0]}"
    return None


def check_summary(state: State) -> State:
    table = state["to_sum"][0]
    model, extra, draft = model_of(state, table), state["extras"][table], state["draft_summary"]
    choices = summary_choices(model, extra, profiler.load())
    draft = {**draft, "group_by": split_in_and_out(draft, choices)}
    good, wrong = summary_problems(draft, choices)
    if wrong and not state["complaints"]:
        return {"complaints": wrong}
    name = f"agg_{model['name'].removeprefix('fct_')}" + ("" if model["name"].endswith("_daily") else "_daily")
    done = [{"name": name, "of": model["name"], "day": extra["day"], "group_by": draft["group_by"], "measures": good, "description": f"{model['name']} per day" + "".join(f" and {g}" for g in draft["group_by"]) + ". For dashboards and trends."}]
    problem = try_summary(model, extra, done[0])
    if problem:
        done, wrong = [], [*wrong, {"name": name, "sql": "the whole summary", "problem": problem}]
    return {"complaints": [], "to_sum": state["to_sum"][1:], "summaries": [*state["summaries"], *done], "rejected": [*state["rejected"], *({"table": name, **w} for w in wrong)]}


# ---------- dbt ----------
def write_project(state: State) -> State:
    project.write(state["design"], state["extras"], state["summaries"])
    return {}


def build_tables(state: State) -> State:
    return {"result": project.build(state["design"])}


def build(checkpointer):
    g = StateGraph(State)
    for node in (prepare, write_columns, check_columns, choose_summaries, write_summary, check_summary, write_project, build_tables):
        g.add_node(node.__name__, node)
    g.add_edge(START, "prepare")
    g.add_edge("prepare", "write_columns")
    g.add_edge("write_columns", "check_columns")
    g.add_conditional_edges("check_columns", lambda s: "write_columns" if s["todo"] else "choose_summaries", ["write_columns", "choose_summaries"])
    g.add_conditional_edges("choose_summaries", lambda s: "write_summary" if s["to_sum"] else "write_project", ["write_summary", "write_project"])
    g.add_edge("write_summary", "check_summary")
    g.add_conditional_edges("check_summary", lambda s: "write_summary" if s["to_sum"] else "write_project", ["write_summary", "write_project"])
    g.add_edge("write_project", "build_tables")
    g.add_edge("build_tables", END)
    return g.compile(checkpointer=checkpointer)
END_OF_FILE
echo '  written  etl_agents/developer/graph.py'
mkdir -p "$(dirname "etl_agents/developer/expressions.py")"
cat > 'etl_agents/developer/expressions.py' <<'END_OF_FILE'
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
END_OF_FILE
echo '  written  etl_agents/developer/expressions.py'
mkdir -p "$(dirname "etl_agents/developer/build.py")"
cat > 'etl_agents/developer/build.py' <<'END_OF_FILE'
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
END_OF_FILE
echo '  written  etl_agents/developer/build.py'
mkdir -p "$(dirname "etl_agents/tests/test_developer.py")"
cat > 'etl_agents/tests/test_developer.py' <<'END_OF_FILE'
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from developer import build as project
from developer import graph
from developer.expressions import check_data, check_text, own_choices
from developer.score import compare
from etl_db import BUILDER, WAREHOUSE, connect, login
from profiler.agent import llm
from psycopg import sql

COLUMNS = {"amount": {"type": "numeric"}, "fee": {"type": "numeric"}, "status": {"type": "text", "values": ["POSTED", "FAILED"]}, "opened_at": {"type": "timestamp"}, "closed_at": {"type": "timestamp"}}


@pytest.mark.parametrize("text", [
    "status = 'POSTED'", "CASE WHEN amount < 100 THEN 'small' ELSE 'large' END", "EXTRACT(EPOCH FROM closed_at - opened_at) / 3600", "fee / NULLIF(amount, 0)",
    "closed_at IS NOT NULL", "opened_at::date", "COALESCE(fee, 0) > 0 AND status IN ('POSTED')", "round(amount * 0.05, 2)", "amount > 2000", "date_trunc('month', opened_at)::date"])
def test_useful_expressions_are_accepted(text):
    clean, problem = check_text("new_column", text, COLUMNS, set(COLUMNS))
    assert problem is None and clean


@pytest.mark.parametrize("text, why", [
    ("status = 'Posted'", "never 'Posted'"), ("CASE status WHEN 'DONE' THEN 1 END", "never 'DONE'"), ("amount > balance", "no column balance"),
    ("sum(amount)", "several rows"), ("rank() OVER (ORDER BY amount)", "several rows"), ("current_date - opened_at::date", "current date"), ("now() - opened_at", "current date"), ("AGE(CURRENT_DATE, opened_at)", "current date"),
    ("(SELECT max(fee) FROM ref.x)", "not allowed"), ("pg_sleep(100)", "not allowed"), ("amount; DROP TABLE x", "without ;"), ("{{ env_var('DW_PASSWORD') }}", "without ;"),
    ("2026 - EXTRACT(YEAR FROM opened_at)", "fixed date"), ("'2026-12-31'::date - opened_at::date", "fixed date"),
    ("amount", "only repeats"), ("1 = 1", "only repeats"), ("amount FROM ref.x", "not a query"), ("case when", "not valid SQL")])
def test_wrong_or_dangerous_expressions_are_refused(text, why):
    clean, problem = check_text("new_column", text, COLUMNS, set(COLUMNS))
    assert clean is None and why in problem


def test_a_division_is_repaired(small_table):
    clean, _ = check_text("share", "payment_id / (balance + 1)", {"payment_id": {"type": "bigint"}, "balance": {"type": "numeric"}}, set())
    assert small_table.execute(f"SELECT {clean} FROM (SELECT 1 AS payment_id, 1 AS balance UNION ALL SELECT 1, -1) AS t ORDER BY 1").fetchall() == [(0.5,), (None,)]


def test_limits_and_groups_that_the_llm_made_up_are_reported():
    assert own_choices("CASE WHEN amount < 50 THEN 'small' WHEN fee > 0 THEN 'medium' END") == ["50", "small", "medium"]


def test_the_check_runs_the_sql_that_dbt_runs():
    text = project.plain_sql(project.table_sql(FCT_DAILY, extra_of(FCT_DAILY)))
    assert "{" not in text and "left join acct.account as account_currency" in text and "from ref.fx_rate" in text
    usable = graph.usable_columns(FCT_DAILY, extra_of(FCT_DAILY), PROFILES)
    assert "closing_balance_cad" in usable and "closing_balance" not in usable


def test_names_must_be_new_and_plain():
    assert "already used" in check_text("amount", "fee > 1", COLUMNS, set(COLUMNS))[1]
    assert "lower case" in check_text("Big Amount", "fee > 1", COLUMNS, set(COLUMNS))[1]


def test_a_new_column_must_say_something_new(small_table):
    query, columns = sql.SQL("SELECT * FROM payment"), ["payment_id", "status", "opened_date", "closed_date", "principal", "interest", "total_paid", "balance"]
    assert check_data(small_table, query, "balance < 0", columns) == ("boolean", None)
    assert "same value" in check_data(small_table, query, "payment_id > 0", columns)[1]
    assert "same as the column status" in check_data(small_table, query, "COALESCE(status, 'x')", columns)[1]


def profile(name, columns, key, links=(), role="event", **values):
    return {"table": name, "rows": 500, "role": role, "purpose": "", "grain": "One row per thing.", "primary_key": key, "unique": [], "links": [{"columns": [c], "to": t, "to_columns": [tc]} for c, t, tc in links],
            "candidates": [], "columns": [{"name": c, "type": t, "kind": "text", "empty": 0, "distinct": 9, **({"values": values[c]} if c in values else {})} for c, t in columns.items()]}


def model(p, name, kind, links=()):
    return {"name": name, "kind": kind, "main": p["table"], "description": f"About {name}.", "grain": p["grain"], "key": p["primary_key"], "joins": [], "links": [{"column": [c], "to": t} for c, t in links],
            "columns": [{"name": c["name"], "from": "main", "column": c["name"], "source": p["table"], "type": c["type"]} for c in p["columns"]]}


ACCOUNT = profile("acct.account", {"account_id": "bigint", "currency_code": "character(3)", "balance": "numeric(18,2)"}, ["account_id"], role="entity", currency_code=["CAD", "USD"])
DAILY = profile("acct.daily", {"account_id": "bigint", "balance_date": "date", "closing_balance": "numeric(18,2)"}, ["account_id", "balance_date"], [("account_id", "acct.account", "account_id")], role="snapshot")
PAYMENT = profile("txn.payment", {"payment_id": "bigint", "account_id": "bigint", "paid_at": "timestamp with time zone", "due_date": "date", "amount": "numeric(18,2)", "currency_code": "character(3)",
                                  "status": "text", "interest_rate": "numeric(6,3)"}, ["payment_id"], [("account_id", "acct.account", "account_id")], currency_code=["CAD", "USD"], status=["DONE", "FAILED"])
PROFILES = {p["table"]: p for p in (ACCOUNT, DAILY, PAYMENT)}
FCT_PAYMENT, FCT_DAILY = model(PAYMENT, "fct_payment", "fact", [("account_id", "dim_account")]), model(DAILY, "fct_daily", "fact", [("account_id", "dim_account")])
DESIGN = {"approved_at": "today", "models": [model(ACCOUNT, "dim_account", "dimension"), FCT_PAYMENT, FCT_DAILY]}


def extra_of(m):
    currency, money = graph.find_money(m, PROFILES)
    return {"day": graph.find_day(m, PROFILES), "currency": currency, "money": money, "derived": []}


def test_amounts_in_several_currencies_get_a_column_in_cad():
    assert [m["name"] for m in extra_of(FCT_PAYMENT)["money"]] == ["amount_cad"]
    daily = extra_of(FCT_DAILY)  # it has no currency of its own: that is the one of the account
    assert daily["currency"]["table"] == "acct.account" and [m["name"] for m in daily["money"]] == ["closing_balance_cad"]


def test_only_numbers_that_can_be_added_up_are_offered():
    choices = graph.summary_choices(FCT_PAYMENT, extra_of(FCT_PAYMENT), PROFILES)
    assert choices["sums"] == ["amount_cad"]  # not the mixed amount, not the rate
    assert "interest_rate" in choices["numbers"] and "amount" not in choices["numbers"]


def test_a_summary_is_checked():
    choices = graph.summary_choices(FCT_PAYMENT, extra_of(FCT_PAYMENT), PROFILES)
    def m(function, column, only="all rows"):
        return {"function": function, "column": column, "filter": only}
    good, wrong = graph.summary_problems({"group_by": ["currency_code"], "measures": [
        m("sum", "amount_cad", "status = DONE"), m("sum", "interest_rate"), m("count", "rows"), m("count", "status", "status = FAILED"), m("sum", "payment_id", "status = DONE"),
        m("count_distinct", "account_id")]}, choices)
    assert [g["name"] for g in good] == ["total_amount_cad_done", "count_failed", "count_done", "distinct_account"]
    assert good[0]["only"] == ["status", "DONE"] and good[1]["column"] == good[2]["column"] == "rows"
    assert [w["name"] for w in wrong] == ["sum of interest_rate"]
    assert "already split" in graph.summary_problems({"group_by": ["status"], "measures": [m("count", "rows", "status = DONE")]}, choices)[1][0]["problem"]


def test_a_column_is_not_used_to_split_and_to_filter():
    choices = graph.summary_choices(FCT_PAYMENT, extra_of(FCT_PAYMENT), PROFILES)
    draft = {"group_by": ["status", "currency_code"], "measures": [{"function": "sum", "column": "amount_cad", "filter": "status = DONE"}]}
    groups = graph.split_in_and_out(draft, choices)
    assert groups == ["currency_code"] and graph.summary_problems({**draft, "group_by": groups}, choices)[1] == []


def test_a_table_without_categories_is_not_split():
    """On the laptop the LLM once split the daily balances by product_family, which does not exist."""
    extra = extra_of(FCT_DAILY)
    choices = graph.summary_choices(FCT_DAILY, extra, PROFILES)
    assert choices["group_by"] == [] and "group_by" not in graph.summary_form(choices).model_fields
    assert graph.split_in_and_out({"group_by": ["product_family"], "measures": []}, choices) == []


def test_names_of_measures_read_well():
    assert graph.name_of("sum", "total_credits_cad", None, set()) == "total_credits_cad"
    assert graph.name_of("count", "rows", ["is_cash", "true"], set()) == "count_cash"
    assert graph.name_of("count", "rows", ["is_cash", "false"], set()) == "count_not_cash"


def test_a_summary_that_fails_never_reaches_dbt(bank):
    deal = profile("txn.transaction", {"transaction_id": "bigint", "transaction_date": "date", "channel_id": "smallint"}, ["transaction_id", "transaction_date"])
    m, extra = model(deal, "fct_deal", "fact"), {"day": "transaction_date", "money": [], "derived": []}
    summary = {"name": "agg_deal_daily", "of": "fct_deal", "day": "transaction_date", "group_by": ["channel_id"], "measures": [], "description": "d"}
    assert graph.try_summary(m, extra, summary) is None
    assert "product_family" in graph.try_summary(m, extra, {**summary, "group_by": ["product_family"]})


def test_money_in_and_money_out_are_never_added_together():
    choices = {"group_by": ["direction", "channel"], "filters": {f"direction = {v}": ["direction", v] for v in ("CREDIT", "DEBIT")}}
    total, incoming = {"function": "sum", "column": "amount_cad", "filter": "all rows"}, {"function": "sum", "column": "amount_cad", "filter": "direction = CREDIT"}
    assert graph.split_in_and_out({"group_by": ["channel"], "measures": [total]}, choices) == ["direction", "channel"]
    assert graph.split_in_and_out({"group_by": ["channel"], "measures": [incoming]}, choices) == ["channel"]


def test_text_of_the_llm_cannot_reach_dbt():
    extra = {**extra_of(FCT_PAYMENT), "derived": [{"name": "is_big", "sql": "amount > 10", "description": "x }} {{ env_var('DW_PASSWORD') }}\ndrop table", "type": "boolean"}]}
    text = project.table_sql(FCT_PAYMENT, extra)
    assert "{{ env_var" not in text and "\ndrop" not in text
    assert "to_cad('amount', 'currency_code', 'due_date')" in text


def test_the_workflow_sends_a_wrong_column_back_once(monkeypatch, tmp_path, bank):
    asked = []

    def ask(system, user, schema, retry=False, name=""):
        asked.append((name, retry))
        if name == "write_columns":
            sql_text = "status = 'DONE'" if retry else "status = 'done'"
            answer = schema(columns=[{"name": "is_done", "sql": sql_text, "description": "d"}]) if "fct_payment" in user else schema(columns=[])
        elif name == "choose_summaries":
            answer = schema(tables=["fct_payment"])
        else:
            answer = schema(group_by=["status"], measures=[{"function": "sum", "column": "amount_cad", "filter": "all rows"}])
        return answer, llm.Usage("m", 1, 1, 0.1, 0.0)

    monkeypatch.setattr(graph.llm, "ask", ask)
    monkeypatch.setattr(graph.profiler, "load", lambda: PROFILES)
    monkeypatch.setattr(graph, "check_data", lambda *a: ("numeric", None))
    monkeypatch.setattr(graph, "try_summary", lambda *a: None)
    monkeypatch.setattr(project, "PROJECT", tmp_path)
    monkeypatch.setattr(project, "build", lambda design: {"tables": 4, "tests": 1, "seconds": 1, "problems": []})
    state = graph.build(InMemorySaver()).invoke({"design": DESIGN}, {"configurable": {"thread_id": "1"}, "recursion_limit": 100})
    assert [c["name"] for c in state["extras"]["txn.payment"]["derived"]] == ["is_done"] and not state["rejected"]
    assert asked.count(("write_columns", True)) == 1
    assert state["summaries"][0]["name"] == "agg_payment_daily"
    assert (tmp_path / "models" / "summaries" / "agg_payment_daily.sql").exists()


def test_dbt_builds_a_dimension_a_fact_and_a_summary(monkeypatch, tmp_path, bank):
    """The real thing on the real bank, under names of its own."""
    channel = profile("ref.channel", {"channel_id": "smallint", "channel_code": "text"}, ["channel_id"], role="reference")
    deal = profile("txn.transaction", {"transaction_id": "bigint", "transaction_date": "date", "channel_id": "smallint", "amount": "numeric(18,2)", "currency_code": "character(3)"},
                   ["transaction_id", "transaction_date"], [("channel_id", "ref.channel", "channel_id")], currency_code=["CAD", "USD"])
    monkeypatch.setattr(project, "PROJECT", tmp_path)
    models = [model(channel, "zz_test_channel", "dimension"), model(deal, "zz_test_deal", "fact", [("channel_id", "zz_test_channel")])]
    design, summary = {"models": models}, {"name": "zz_test_daily", "of": "zz_test_deal", "day": "transaction_date", "group_by": ["channel_id"], "description": "d",
                                           "measures": [{"name": "total_cad", "function": "sum", "column": "amount_cad", "only": None, "description": "d"}]}
    currency, money = graph.find_money(models[1], {"ref.channel": channel, "txn.transaction": deal})
    try:
        project.write(design, {"txn.transaction": {"day": "transaction_date", "currency": currency, "money": money, "derived": []}}, [summary])
        result = project.build(design)
        assert result == {**result, "tables": 3, "tests": 4, "problems": []}  # two keys, one link, one summary that adds up
        right = bank.execute("SELECT sum(amount) FROM txn.transaction WHERE currency_code = 'CAD'").fetchone()[0]
        assert bank.execute(f"SELECT sum(amount_cad) FROM {WAREHOUSE}.zz_test_deal WHERE currency_code = 'CAD'").fetchone()[0] == right
        assert bank.execute(f"SELECT count(*) FROM {WAREHOUSE}.zz_test_deal WHERE amount_cad IS NULL").fetchone()[0] == 0
    finally:
        with connect(login(BUILDER)) as conn:
            for t in ("zz_test_daily", "zz_test_deal", "zz_test_channel"):
                conn.execute(f"DROP TABLE IF EXISTS {WAREHOUSE}.{t}")


def test_the_score_compares_values_and_skips_empty_columns():
    found, missing = compare({"a": (3, 3, 11), "b": (3, 3, 12), "c": (3, 0, 0)}, {"x": (3, 3, 11), "b": (3, 3, 99)})
    assert found == {"a": "x"} and missing == ["b"]
END_OF_FILE
echo '  written  etl_agents/tests/test_developer.py'
echo "4 files written."
