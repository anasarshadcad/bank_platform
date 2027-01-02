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
