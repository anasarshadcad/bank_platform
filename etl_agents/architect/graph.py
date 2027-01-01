"""The Architect: designs the warehouse from the Profiler's results, then waits for a person.

    plan (one schema at a time) -> check_plan -> columns (one table at a time) -> check_design -> human -> done
                ^________________|                      ^_________________________________________|

A LangGraph workflow with a checkpoint file: it can stop anywhere (closed terminal, no Ollama) and go on from there. At `human` it
always stops. Nothing is built from a design that a person has not approved.
"""
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, create_model

from architect import joins
from etl_db import connect
from profiler import agent as profiler
from profiler.agent import llm

PLAN_SYSTEM = """You are the data architect of a Canadian retail bank. You design a warehouse (star schema) that analysts and dashboards will use. You see the source tables of one part of the bank.

For EVERY numbered table choose one decision from its own list of options:
- fact: something that happened or was measured, and that analysts will count, sum or follow over time (payments, alerts, applications, daily balances). It gets its own warehouse table.
- dimension: a thing that facts are about and that analysts group and filter by (a customer, a card, a shop). It gets its own warehouse table.
- fold: too small or too dependent to stand alone. Its columns move into the tables that use it. Right for lookup lists (types, categories, currencies, cities), and for tables that only add details to one other table: usually those with at most one row for each row of it, such as the current rating, address or limit of a customer or an account.
- skip: of no use to analysts, for example technical logs, or a history whose current value is already in another table.

A table of events is a fact even if few other tables use it. Give a reason of at most 12 words, about this table."""

COLUMNS_SYSTEM = """You are the data architect of a Canadian retail bank. You design one table of a warehouse that analysts and dashboards will use.

- description: one sentence for analysts: what one row is, and what the table is good for.
- keep: the numbers of the columns to include. Key columns are included anyway.

Keep what analysts filter, group, count or sum by: amounts, dates, statuses, types, names of categories and places. Keep the readable name or code of a lookup, not both unless both are useful. Leave out technical details, columns that are always empty, columns that repeat another one, and details nobody would put in a report."""


CHANGE_SYSTEM = """You change one table of a data warehouse because a reviewer asked for it. You see the columns that are in the table now, and the columns that could be added.

- remove: the columns of the table that the reviewer does not want. Empty if they do not ask to remove anything.
- add: the columns that the reviewer wants and that could be added. Empty if they do not ask for more.
- note: empty, or one sentence when the reviewer asks for something that is in neither list.

Change only what the reviewer asks for. Never pick a column that is only a bit similar to what they ask for."""


class Decision(BaseModel):
    number: int
    decision: Literal["fact", "dimension", "fold", "skip"]
    reason: str


class Plan(BaseModel):
    decisions: list[Decision]


class Columns(BaseModel):
    description: str
    keep: list[int]


def change_form(kept: list[str], others: list[str]) -> type[BaseModel]:
    """The answer to a comment, by name. Only names that exist are possible: a small model miscounts numbers in a long list."""
    def some_of(names):
        return (list[Literal[tuple(names)]], ...) if names else (list[str], ...)
    return create_model("Change", remove=some_of(kept), add=some_of(others), note=(str, ...))


class State(TypedDict, total=False):
    singles: dict       # joins.one_per_parent
    options: dict       # {table: the decisions that are possible}, for the person
    choices: dict       # the same after the house rules, for the LLM
    schemas: list       # still to plan
    decisions: dict     # {table: {decision, reason, by}}
    complaints: dict    # {schema: [what was wrong with the plan]}
    retried: list
    todo: list          # main tables whose columns are still to be chosen
    models: dict        # {main table: the design of its warehouse table}
    comments: dict      # {main table: what the person wants changed}
    questions: list     # what the person should look at
    usage: list
    approved: bool


def remember(state: State, usage, table: str | None = None) -> list:
    return [*state.get("usage", []), {"model": usage.model, "input": usage.input_tokens, "output": usage.output_tokens, "seconds": usage.seconds, "cost": usage.cost, "table": table}]


def prepare(_: State) -> State:
    profiles = profiler.load()
    with connect(autocommit=True) as conn:
        singles = joins.one_per_parent(conn, profiles)
        lost = joins.events_lost(conn, profiles, singles)
    possible = joins.options(profiles, singles)
    return {"singles": singles, "options": possible, "choices": joins.house_rules(profiles, possible, lost), "schemas": sorted({t.split(".")[0] for t in profiles}), "decisions": {},
            "complaints": {}, "retried": [], "models": {}, "comments": {}, "questions": [], "usage": [], "approved": False}


# ---------- which tables ----------
def plan_prompt(state: State, profiles: dict, tables: list[str]) -> str:
    lines = []
    for i, t in enumerate(tables, 1):
        p = profiles[t]
        used_by = sorted(o for o, q in profiles.items() if q["rows"] and o != t and any(k["to"] == t for k in q["links"]))
        lines.append(f"{i}. {t}: {p['purpose']} {p['grain']}")
        lines.append(f"   {p['role']}, {p['rows']:,} rows. Used by: {', '.join(used_by) or 'no other table'}. Points to: {', '.join(sorted({k['to'] for k in p['links']})) or 'none'}")
        single = [parent for parent, children in state["singles"].items() if any(c["table"] == t for c in children)]
        if single:
            lines.append(f"   Has at most one row for each row of {', '.join(single)}")
        lines.append(f"   Options: {', '.join(state['choices'][t])}")
    return "\n".join(lines)


def plan(state: State) -> State:
    profiles, schema = profiler.load(), state["schemas"][0]
    tables = [t for t in profiles if t.startswith(schema + ".") and state["options"][t] != ["skip"]]
    decisions, usage = dict(state["decisions"]), state["usage"]
    decisions.update({t: {"decision": "skip", "reason": "no rows yet", "by": "code"} for t in profiles if t.startswith(schema + ".") and t not in tables})
    if tables:
        user = plan_prompt(state, profiles, tables)
        if state["complaints"].get(schema):
            before = [f"{i}. {t}: {decisions[t]['decision']}" for i, t in enumerate(tables, 1) if t in decisions]
            user += "\n\nYour earlier plan:\n" + "\n".join(before) + "\n\nIt had these problems. Fix them and give the whole plan again:\n- " + "\n- ".join(state["complaints"][schema])
        answer, u = llm.ask(PLAN_SYSTEM, user, Plan, retry=schema in state["retried"], name="plan_schema")
        usage = remember(state, u)
        decisions.update({tables[d.number - 1]: {"decision": d.decision, "reason": d.reason.strip(), "by": "architect"}
                          for d in answer.decisions if 1 <= d.number <= len(tables)})
    return {"decisions": decisions, "schemas": state["schemas"][1:], "usage": usage}


def plan_problems(state: State, profiles: dict) -> dict[str, list[str]]:
    """What is wrong with the plan, per schema. Structure only: which table deserves a place is for the LLM and the person."""
    problems = {}
    decisions = state["decisions"]
    reached = {j["table"] for t in profiles if joins.is_model(decisions, t) for j in joins.available(profiles, decisions, state["singles"], t)[1]}
    for t in profiles:
        decision = decisions.get(t, {}).get("decision")
        text = None
        if decision is None:
            text = f"{t} has no decision"
        elif decision not in state["choices"][t]:
            text = f"{t} cannot be '{decision}', only {' or '.join(state['choices'][t])}"
        elif decision == "fold" and t not in reached:
            text = f"{t} is folded, but no warehouse table can use it: every table that points to it is skipped or not reachable"
        if text:
            problems.setdefault(t.split(".")[0], []).append(text)
    return problems


def check_plan(state: State) -> State:
    profiles = profiler.load()
    problems = plan_problems(state, profiles)
    again = {s: p for s, p in problems.items() if s not in state["retried"]}
    if again:
        return {"complaints": again, "schemas": sorted(again), "retried": [*state["retried"], *again]}
    # A second try did not help: take the safe choice and tell the person
    decisions, questions = dict(state["decisions"]), []
    for text in (x for p in problems.values() for x in p):
        t = text.split(" ")[0]
        choice = {"event": "fact", "snapshot": "fact", "entity": "dimension"}.get(profiles[t]["role"], "skip")
        choice = choice if choice in state["choices"][t] else "skip"
        decisions[t] = {"decision": choice, "reason": "the plan could not be used, set by code", "by": "code"}
        questions.append(f"{text}. I made it '{choice}'. Is that right?")
    return {"decisions": decisions, "questions": questions, "complaints": {}, "schemas": [], "todo": [t for t in profiles if joins.is_model(decisions, t)]}


# ---------- which columns ----------
def columns_prompt(p: dict, kind: str, choices: list[dict], fixed: list[dict], profiles: dict) -> str:
    facts = {(t, c["name"]): c for t in {x["source"] for x in choices} for c in profiles[t]["columns"]}
    lines = [f"Warehouse table: {kind}, built from {p['table']}. {p['purpose']} {p['grain']}", f"Key columns, always included: {', '.join(c['name'] for c in fixed)}", "Columns to choose from:"]
    for i, c in enumerate(choices, 1):
        f = facts[c["source"], c["column"]]
        note = "always empty" if f["empty"] == profiles[c["source"]]["rows"] else "values: " + ", ".join(f["values"][:6]) if f.get("values") else c["type"].split("(")[0]
        lines.append(f"{i}. {c['name']}" + ("" if c["from"] == "main" else f" (from {c['source']})") + f": {note}")
    return "\n".join(lines)


def columns(state: State) -> State:
    profiles, table = profiler.load(), state["todo"][0]
    p, decision = profiles[table], state["decisions"][table]
    offered, all_joins = joins.available(profiles, state["decisions"], state["singles"], table)
    fixed, choices = [c for c in offered if c["fixed"]], [c for c in offered if not c["fixed"]]
    before, comment, questions = state["models"].get(table), state["comments"].get(table), state["questions"]
    if before and comment:  # asking for the difference works better than asking for the whole list again, which a small model tends to repeat unchanged
        have = {c["name"] for c in before["columns"]}
        kept, others = [c["name"] for c in choices if c["name"] in have], [c["name"] for c in choices if c["name"] not in have]
        prompt = f"Table {before['name']}: {before['description']}\nIn the table now: {', '.join(kept)}\nCould be added: {', '.join(others) or 'nothing'}\n\nThe reviewer says: {comment}"
        answer, u = llm.ask(CHANGE_SYSTEM, prompt, change_form(kept, others), name="change_columns")
        now = (set(kept) | set(answer.add)) - set(answer.remove)
        keep, description = {i for i, c in enumerate(choices, 1) if c["name"] in now}, before["description"]
        if now == set(kept):
            questions = [*questions, f"{before['name']} was not changed by your comment. {answer.note}".strip()]
    else:
        answer, u = llm.ask(COLUMNS_SYSTEM, columns_prompt(p, decision["decision"], choices, fixed, profiles), Columns, name="choose_columns")
        keep, description = set(answer.keep), answer.description.strip()
    chosen = [c for i, c in enumerate(choices, 1) if i in keep]
    chosen = [c for c in offered if c["fixed"] or c in chosen]
    names = {c["column"] for c in chosen if c["from"] == "main"}
    model = {"name": joins.model_name(table, decision["decision"]), "kind": decision["decision"], "main": table, "description": description, "grain": p["grain"],
             "key": p["primary_key"], "columns": [{k: v for k, v in c.items() if k != "fixed"} for c in chosen], "joins": joins.needed_joins(all_joins, chosen),
             "links": [{"column": k["columns"], "to": joins.model_name(k["to"], state["decisions"][k["to"]]["decision"])}
                       for k in p["links"] if joins.is_model(state["decisions"], k["to"]) and k["to"] != table],
             "rules": [r["text"] for r in profiler.rules_of(p) if set(r["columns"]) <= names]}  # the QA agent turns these into tests
    return {"models": {**state["models"], table: model}, "todo": state["todo"][1:], "usage": remember(state, u, table), "questions": questions,
            "comments": {t: c for t, c in state["comments"].items() if t != table}}


def check_design(state: State) -> State:
    """Runs every join on the real data, and collects what the person should know before saying yes."""
    profiles, questions = profiler.load(), [q for q in state["questions"] if q.endswith("Is that right?") or "was not changed by your comment" in q]
    models = {t: m for t, m in state["models"].items() if joins.is_model(state["decisions"], t)}
    with connect(autocommit=True) as conn:
        for t, m in models.items():
            m["rows"] = conn.execute(joins.sql.SQL("SELECT count(*) FROM {}").format(joins.sql.Identifier(*t.split(".")))).fetchone()[0]
            problem = joins.check_rows(conn, m, m["rows"])
            if problem:
                questions.append(f"PROBLEM: {problem}")
            questions += [f"{m['name']} takes details from {j['table']}. Today there is at most one row per {j['left'].replace('main', t)}, but the schema does not promise it."
                          for j in m["joins"] if j["one_per_parent"] and not j["where"] and not _promised(profiles[j["table"]], j)]
    used = {c["source"] for m in models.values() for c in m["columns"]} | {j["table"] for m in models.values() for j in m["joins"]}
    unused = [t for t, d in state["decisions"].items() if d["decision"] == "fold" and t not in used]
    if unused:
        questions.append(f"Folded, but not used by any table: {', '.join(unused)}")
    return {"models": models, "questions": questions}


def _promised(p: dict, join: dict) -> bool:
    key = [b for _, b in join["on"]]
    return p["primary_key"] == key or key in p["unique"]


# ---------- the person ----------
def human(state: State) -> State:
    """Stops here until review.py sends an answer: {"approve": true}, or {"set": {table: decision}, "change": {table: comment}}."""
    answer = interrupt({"models": len(state["models"]), "questions": state["questions"]})
    if answer.get("approve"):
        return {"approved": True}
    profiles, decisions = profiler.load(), dict(state["decisions"])
    decisions.update({t: {"decision": d, "reason": "decided by the reviewer", "by": "person"} for t, d in answer.get("set", {}).items()})
    changed = set(answer.get("set", {}))

    def offer(t, by):
        return joins.available(profiles, by, state["singles"], t)
    # a new decision about one table also changes what the tables around it can offer
    todo = [t for t in profiles if joins.is_model(decisions, t)
            and (t in changed or t in answer.get("change", {}) or t not in state["models"] or (changed and offer(t, decisions) != offer(t, state["decisions"])))]
    return {"decisions": decisions, "comments": answer.get("change", {}), "todo": todo, "questions": [q for q in state["questions"] if q.split(" ")[0] not in changed and "was not changed by your comment" not in q]}


def build(checkpointer):
    g = StateGraph(State)
    for node in (prepare, plan, check_plan, columns, check_design, human):
        g.add_node(node.__name__, node)
    g.add_edge(START, "prepare")
    g.add_edge("prepare", "plan")
    g.add_conditional_edges("plan", lambda s: "plan" if s["schemas"] else "check_plan", ["plan", "check_plan"])
    g.add_conditional_edges("check_plan", lambda s: "plan" if s["schemas"] else "columns", ["plan", "columns"])
    g.add_conditional_edges("columns", lambda s: "columns" if s["todo"] else "check_design", ["columns", "check_design"])
    g.add_edge("check_design", "human")
    g.add_conditional_edges("human", lambda s: END if s["approved"] else "columns" if s["todo"] else "check_design", [END, "columns", "check_design"])
    return g.compile(checkpointer=checkpointer)
