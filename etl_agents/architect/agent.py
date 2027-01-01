"""Runs the Architect and answers it.

    cd etl_agents
    python -m architect.agent                                     # design the warehouse, then stop for a person. Continues an interrupted run
    python -m architect.agent --change fct_transfer "add the name of the destination country"
    python -m architect.agent --set cust.beneficiary=skip aml.pep_flag=dimension
    python -m architect.agent --approve
    python -m architect.agent --fresh                             # throw the design away and start again

Needs output/profile.json from the Profiler. Writes output/DESIGN.md (to read) and output/design.json (for the next agent).
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from architect import joins
from architect.graph import build
from profiler import agent as profiler
from profiler.agent import HERE, llm, tracing

OUTPUT = HERE / "output"
CHECKPOINT, DESIGN_JSON, DESIGN_MD = OUTPUT / "architect.sqlite", OUTPUT / "design.json", OUTPUT / "DESIGN.md"
CONFIG = {"configurable": {"thread_id": "warehouse"}, "recursion_limit": 500}


def report(state: dict, approved_at: str | None) -> str:
    models = sorted(state["models"].values(), key=lambda m: (m["kind"], m["name"]))
    counts = {d: sum(x["decision"] == d for x in state["decisions"].values()) for d in joins.DECISIONS}
    out = ["# Warehouse design", "", f"**Approved by a person on {approved_at}**" if approved_at else "**Draft, waiting for approval**", "",
           f"{len(state['decisions'])} source tables: {counts['dimension']} dimensions, {counts['fact']} facts, {counts['fold']} folded into other tables, {counts['skip']} left out. "
           "Designed by the Architect agent. Joins are worked out and tested by code: none of them changes the number of rows.", ""]
    if state["questions"]:
        out += ["## Please look at", "", *[f"- {q}" for q in state["questions"]], ""]
    names = {m["name"] for m in models}
    edges = sorted({(m["name"], k["to"]) for m in models for k in m["links"] if k["to"] in names and k["to"].startswith("dim_")})
    out += ["## How the tables connect", "", "```mermaid", "graph LR", *[f"  {a} --> {b}" for a, b in edges], "```", ""]
    for kind, title in (("dimension", "Dimensions"), ("fact", "Facts")):
        out += [f"## {title}", ""]
        for m in (m for m in models if m["kind"] == kind):
            out += [f"### {m['name']}", "", m["description"], "", f"- {m['grain']} ({m['rows']:,} rows, from `{m['main']}`)", f"- Why: {state['decisions'][m['main']]['reason']}"]
            for source in dict.fromkeys(c["source"] for c in m["columns"]):
                out.append(f"- From `{source}`: {', '.join(c['name'] for c in m['columns'] if c['source'] == source)}")
            out.append("")
    for decision, title in (("fold", "Folded into other tables"), ("skip", "Left out")):
        out += [f"## {title}", "", *[f"- `{t}`: {d['reason']}" for t, d in sorted(state["decisions"].items()) if d["decision"] == decision], ""]
    return "\n".join(out)


def save(state: dict):
    approved_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if state["approved"] else None
    DESIGN_JSON.write_text(json.dumps({"approved_at": approved_at, "models": list(state["models"].values()), "decisions": state["decisions"], "questions": state["questions"]},
                                      indent=1, ensure_ascii=False), encoding="utf-8")
    DESIGN_MD.write_text(report(state, approved_at), encoding="utf-8")


def show(state: dict):
    models = sorted(state["models"].values(), key=lambda m: (m["kind"], m["name"]))
    for m in models:
        print(f"  {m['name']:<28} {m['rows']:>9,} rows  {len(m['columns']):>2} columns  from {', '.join(dict.fromkeys(c['source'] for c in m['columns']))}")
    skipped = [t for t, d in state["decisions"].items() if d["decision"] == "skip" and d["reason"] != "no rows yet"]
    print(f"\nleft out: {', '.join(skipped) or 'nothing'}")
    print(f"left out because they are empty: {sum(d['reason'] == 'no rows yet' for d in state['decisions'].values())}")
    if state["questions"]:
        print("\nPlease look at:\n  " + "\n  ".join(state["questions"]))


def progress(update: dict, before: dict):
    for node, s in update.items():
        if node == "plan":
            print(f"  planned, {len(s['schemas'])} parts of the bank to go   {s['usage'][-1]['seconds'] if s['usage'] else 0}s", flush=True)
        elif node == "check_plan":
            for problems in s["complaints"].values():
                print("  plan sent back: " + "; ".join(problems), flush=True)
        elif node == "columns":
            m = s["models"][s["usage"][-1]["table"]]
            old = before.get(m["main"])
            print(f"  {m['name']:<28} {len(m['columns']):>2} columns   {len(s['todo'])} to go   {s['usage'][-1]['seconds']}s", flush=True)
            if old:
                was, now = [c["name"] for c in old["columns"]], [c["name"] for c in m["columns"]]
                print(f"    added: {', '.join(c for c in now if c not in was) or 'nothing'}\n    removed: {', '.join(c for c in was if c not in now) or 'nothing'}", flush=True)
        elif node == "check_design":
            print("  joins tested on the real data", flush=True)


def table_of(name: str, state: dict) -> str:
    """People may write fct_transfer or txn.transfer."""
    for t, m in state["models"].items():
        if name in (t, m["name"]):
            return t
    if name in state["decisions"]:
        return name
    sys.exit(f"Unknown table: {name}. See output/DESIGN.md for the names.")


def answer_of(args, state: dict) -> dict | None:
    if args.approve:
        return {"approve": True}
    answer = {}
    if args.change:
        table = table_of(args.change[0], state)
        if table not in state["models"]:
            sys.exit(f"{args.change[0]} is not a warehouse table. To make it one: --set {table}=fact")
        answer["change"] = {table: args.change[1]}
    for item in args.set or []:
        name, _, decision = item.partition("=")
        table = table_of(name, state)
        if decision not in state["options"][table]:
            sys.exit(f"{table} can be: {', '.join(state['options'][table])}")
        answer.setdefault("set", {})[table] = decision
    return answer or None


def main() -> int:
    cli = argparse.ArgumentParser(description="Design the warehouse")
    cli.add_argument("--approve", action="store_true", help="accept the design")
    cli.add_argument("--change", nargs=2, metavar=("TABLE", "COMMENT"), help="ask for other columns in one warehouse table")
    cli.add_argument("--set", nargs="+", metavar="TABLE=DECISION", help="overrule the decision about a source table")
    cli.add_argument("--fresh", action="store_true", help="throw the design away and start again")
    args = cli.parse_args()
    if not profiler.load():
        sys.exit("No profile yet. Run: python -m profiler.agent")
    if args.fresh:
        CHECKPOINT.unlink(missing_ok=True)

    conn = sqlite3.connect(CHECKPOINT, check_same_thread=False)
    try:
        graph = build(SqliteSaver(conn))
        now = graph.get_state(CONFIG)
        waiting = now.next == ("human",)
        answer = answer_of(args, now.values) if waiting else None
        if not waiting and (args.approve or args.change or args.set):
            sys.exit("The design is already approved. To change it: --fresh" if now.values.get("approved") else "There is no finished design yet. Run: python -m architect.agent")
        if waiting and answer is None:
            print("The design is waiting for you:\n")
        elif now.values.get("approved"):
            print("This design is approved:\n")
        else:
            step = Command(resume=answer) if answer else None if now.next else {}
            try:
                with tracing.trace("architect", "review" if answer else "design", tags=["etl"]):
                    for update in graph.stream(step, CONFIG, stream_mode="updates"):
                        progress({k: v for k, v in update.items() if k != "__interrupt__"}, now.values.get("models", {}) if answer else {})
            except llm.LLMError as e:
                sys.exit(f"Stopped: {e}\nRun the same command again to continue from here." if not answer else f"Stopped: {e}\nRun: python -m architect.agent")
            finally:
                tracing.flush()
            print()
        state = graph.get_state(CONFIG).values
        save(state)
        show(state)
        print(f"\nThe whole design: {DESIGN_MD}")
        if state["approved"]:
            print("APPROVED")
        else:
            print('Happy with it:   python -m architect.agent --approve\nChange a table:  python -m architect.agent --change fct_transfer "what you want"\n'
                  "Overrule it:     python -m architect.agent --set cust.beneficiary=skip")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
