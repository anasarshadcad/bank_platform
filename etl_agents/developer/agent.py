"""Runs the dbt Developer on the approved design.

    cd etl_agents
    python -m developer.agent              # write the dbt project and build the tables. Continues an interrupted run
    python -m developer.agent --fresh      # start again
    python -m developer.agent --drop fct_fx_rate.is_major_pair dim_account.risk_group      # leave out columns you do not want, no LLM
    python -m developer.build              # only build the tables again, no LLM

Needs output/design.json with your approval. Writes the dbt project in dbt_project/ and a report in output/BUILD.md, and builds the
tables in the schema `warehouse`.
"""
import argparse
import json
import sqlite3
import sys

from langgraph.checkpoint.sqlite import SqliteSaver

from architect.agent import DESIGN_JSON
from developer.build import PROJECT
from developer.expressions import own_choices
from developer.graph import build
from etl_db import BUILDER, WAREHOUSE, login
from profiler import agent as profiler
from profiler.agent import HERE, llm, tracing

CHECKPOINT, BUILD_MD = HERE / "output" / "developer.sqlite", HERE / "output" / "BUILD.md"


def approved_design() -> dict:
    design = json.loads(DESIGN_JSON.read_text(encoding="utf-8")) if DESIGN_JSON.exists() else {}
    if not design.get("approved_at"):
        sys.exit("There is no approved design. Run: python -m architect.agent, look at it, then: python -m architect.agent --approve")
    return design


def report(state: dict) -> str:
    result, models = state["result"], {m["main"]: m for m in state["design"]["models"]}
    new = [(models[t]["name"], c) for t, e in state["extras"].items() for c in e["derived"]]
    money = [(models[t]["name"], c) for t, e in state["extras"].items() for c in e["money"]]
    out = ["# What the dbt Developer built", "", f"{result['tables']} tables in the schema `{WAREHOUSE}`, {result['tests']} dbt tests, {len(result['problems'])} problems. "
           f"From the design approved on {state['design']['approved_at']}. The dbt project is in `dbt_project/`.", ""]
    if result["problems"]:
        out += ["## Problems", "", *[f"- {p}" for p in result["problems"]], ""]
    limits = [(t, c, own_choices(c["sql"])) for t, c in new if own_choices(c["sql"])]
    if limits:
        out += ["## Please look at", "", "The LLM chose these limits and groups itself. The bank may use others.", "", *[f"- {t}.{c['name']}: {', '.join(n)}" for t, c, n in limits], ""]
    out += ["## New columns, written by the LLM and checked on the data", "", "| Table | Column | SQL | Meaning |", "|---|---|---|---|",
            *[f"| {t} | {c['name']} | `{c['sql'].replace('|', chr(92) + '|')}` | {c['description']} |" for t, c in new], "",
            "## Amounts in Canadian dollars, added by code", "", *[f"- {t}: {c['name']}" for t, c in money], "", "## Daily summaries", ""]
    for s in state["summaries"]:
        out += [f"### {s['name']}", "", s["description"], "", f"- From `{s['of']}`, per day ({s['day']})" + (f" and {', '.join(s['group_by'])}" if s["group_by"] else ""),
                *[f"- {m['name']}: {m['function']} of {m['column']}" + (f", only {' = '.join(m['only'])}" if m["only"] else "") for m in s["measures"]], ""]
    out += ["## Left out, because a check failed twice", "", *[f"- {r['table']}.{r['name']}: `{r['sql']}`. {r['problem']}" for r in state["rejected"]], ""]
    return "\n".join(out)


def without(state: dict, names: list[str]) -> dict:
    """The extras and summaries after a person has taken out some of the LLM's columns. A measure or split that used one goes too."""
    tables = {m["name"]: m["main"] for m in state["design"]["models"]}
    extras, summaries = {t: {**e, "derived": list(e["derived"])} for t, e in state["extras"].items()}, state["summaries"]
    for name in names:
        table, _, column = name.partition(".")
        derived = extras[tables[table]]["derived"] if table in tables else []
        if column not in {c["name"] for c in derived}:
            sys.exit(f"{name} is not a column that the LLM added. See output/BUILD.md for the names. Nothing was changed.")
        extras[tables[table]]["derived"] = [c for c in derived if c["name"] != column]
        summaries = [s if s["of"] != table else {**s, "group_by": [g for g in s["group_by"] if g != column],
                                                 "description": s["description"].replace(f" and {column}", ""),
                                                 "measures": [m for m in s["measures"] if m["column"] != column and (not m["only"] or m["only"][0] != column)]} for s in summaries]
    return {"extras": extras, "summaries": summaries}


def progress(update: dict, state: dict):
    for node, s in update.items():
        if node == "check_columns":
            if s["complaints"]:
                print("    sent back: " + "; ".join(f"{c['name']}: {c['problem']}" for c in s["complaints"]), flush=True)
            else:
                table = state["todo"][0]
                name = next(m["name"] for m in state["design"]["models"] if m["main"] == table)
                print(f"  {name:<30} new columns: {', '.join(c['name'] for c in s['extras'][table]['derived']) or 'none'}   {len(s['todo'])} to go   {state['usage'][-1]['seconds']}s", flush=True)
        elif node == "choose_summaries":
            print(f"  daily summaries to write: {len(s['to_sum'])}", flush=True)
        elif node == "check_summary":
            if s["complaints"]:
                print("    sent back: " + "; ".join(f"{c['name']}: {c['problem']}" for c in s["complaints"]), flush=True)
            elif len(s["summaries"]) > len(state["summaries"]):
                x = s["summaries"][-1]
                print(f"  {x['name']:<30} {', '.join(m['name'] for m in x['measures'])}   by day{''.join(', ' + g for g in x['group_by'])}   {state['usage'][-1]['seconds']}s", flush=True)
        elif node == "write_project":
            print(f"  dbt project written: {PROJECT}\n  dbt builds the tables now, this can take some minutes", flush=True)


def main() -> int:
    cli = argparse.ArgumentParser(description="Write and build the warehouse")
    cli.add_argument("--fresh", action="store_true", help="start again")
    cli.add_argument("--drop", nargs="+", metavar="TABLE.COLUMN", help="leave out columns that the LLM added")
    args = cli.parse_args()
    if args.drop and args.fresh:
        sys.exit("Use --drop or --fresh, not both")
    design = approved_design()
    if not profiler.load():
        sys.exit("No profile yet. Run: python -m profiler.agent")
    if not login(BUILDER).get("DB_PASSWORD"):
        sys.exit("No login that may build tables. Run: python install.py")
    if args.fresh:
        CHECKPOINT.unlink(missing_ok=True)
    config = {"configurable": {"thread_id": design["approved_at"]}, "recursion_limit": 1000}  # a newly approved design starts from the beginning

    conn = sqlite3.connect(CHECKPOINT, check_same_thread=False)
    try:
        graph = build(SqliteSaver(conn))
        now = graph.get_state(config)
        if args.drop:
            if not now.values.get("result"):
                sys.exit("Nothing is built yet. Run: python -m developer.agent")
            graph.update_state(config, without(now.values, args.drop), as_node="check_summary")  # goes on with writing the project
            now = graph.get_state(config)
        if now.values.get("result") and not now.next:
            print("This design is already built. To build the tables again: python -m developer.build. To write everything again: --fresh\n")
        else:
            state = dict(now.values)
            try:
                with tracing.trace("dbt_developer", "build", tags=["etl"]):
                    for update in graph.stream(None if now.next else {"design": design}, config, stream_mode="updates"):
                        state.setdefault("design", design)
                        progress(update, state)
                        for s in update.values():
                            state.update(s or {})
            except llm.LLMError as e:
                sys.exit(f"Stopped: {e}\nRun the same command again to continue from here.")
            finally:
                tracing.flush()
            print()
        state = graph.get_state(config).values
        BUILD_MD.write_text(report(state), encoding="utf-8")
        result = state["result"]
        print(f"{result['tables']} tables in the schema {WAREHOUSE}, {result['tests']} dbt tests")
        print(f"new columns: {sum(len(e['derived']) for e in state['extras'].values())} by the LLM, {sum(len(e['money']) for e in state['extras'].values())} in Canadian dollars by code; "
              f"daily summaries: {len(state['summaries'])}; left out after two tries: {len(state['rejected'])}")
        for p in result["problems"]:
            print(f"  PROBLEM {p}")
        print(f"The report: {BUILD_MD}")
        print("FAILED" if result["problems"] else "PASSED")
        return 1 if result["problems"] else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
