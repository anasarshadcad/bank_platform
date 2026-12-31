"""The Profiler: reads every source table and writes down what it is, what one row means, and which rules its data follows.

    cd etl_agents
    python -m profiler.agent                               # all tables, continues where an earlier run stopped
    python -m profiler.agent --tables card.card txn.transfer
    python -m profiler.agent --fresh                       # forget earlier results
    python -m profiler.agent --no-llm                      # only measure, takes seconds

Code measures the table and lists the candidate rules. The LLM explains the table and decides which candidates are real business rules.
Results: output/profile.json (for the next agents) and output/PROFILE.md (for people).
"""
import argparse
import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

HERE = Path(__file__).resolve().parent.parent
sys.path.append(str(HERE.parent / "chat_agents"))  # both teams use the same LLM module and its settings in chat_agents/.env

from agents import llm, tracing

from etl_db import connect
from profiler.measure import measure
from profiler.rules import find_rules
from source_policy import BLOCKED, SCHEMAS

PROFILE_JSON, PROFILE_MD = HERE / "output" / "profile.json", HERE / "output" / "PROFILE.md"

SYSTEM = """You are a senior data engineer at a Canadian retail bank. You document one source table for the people who will build the data warehouse.

Fill in:
- purpose: one plain sentence, what the bank records in this table.
- grain: what exactly one row stands for, starting with "One row per".
- role: "reference" (small lookup list), "entity" (a thing with its current state, such as a customer or a card), "event" (something that happened at a moment, or an amount), "snapshot" (state repeated per day or per period), "history" (earlier versions of an entity, or changes of its status), "link" (connects two entities).
- rules and coincidences: the numbers of the candidate rules. Every number goes into exactly one of the two lists.

A candidate rule is true in today's rows. Decide if it must be true tomorrow as well:
- rules: it follows from what the columns mean. A bank would call a row that breaks it a data error. Examples of the reasoning: a period cannot end before it starts; an id and the date that belongs to it are filled together; a closing date exists only for closed things; a payment amount is above zero.
- coincidences: it only happens to hold so far. Nothing in the meaning of the two columns connects them, or a normal business event could break it tomorrow.
Judge each candidate by the meaning of its columns, not by how many rows it was seen in."""


class TableNotes(BaseModel):
    purpose: str
    grain: str
    role: Literal["reference", "entity", "event", "snapshot", "history", "link"]
    rules: list[int]
    coincidences: list[int]


def describe(profile: dict) -> str:
    """The table as the LLM sees it: numbers and category values, never a row."""
    lines = [f"Table {profile['table']}, {profile['rows']:,} rows", f"Primary key: {', '.join(profile['primary_key']) or 'none'}"]
    lines += [f"Link: {', '.join(k['columns'])} -> {k['to']}" for k in profile["links"]]
    lines.append("Columns:")
    for c in profile["columns"]:
        facts = [c["type"].replace("character varying", "text").replace("timestamp with time zone", "timestamp")]
        if profile["rows"]:
            facts.append("always empty" if c["empty"] == profile["rows"] else f"{100 * c['empty'] / profile['rows']:.0f}% empty" if c["empty"] else "never empty")
        if c.get("values"):
            facts.append("values: " + ", ".join(c["values"]))
        elif c["min"] is not None and c["name"] not in profile["primary_key"] and not c["name"].endswith("_id"):
            facts.append(f"from {c['min'][:16]} to {c['max'][:16]}")
        lines.append(f"- {c['name']}: {'; '.join(facts)}")
    lines.append("Candidate rules:" if profile["candidates"] else "Candidate rules: none, leave both lists empty")
    lines += [f"{r['id']}. {r['text']}" for r in profile["candidates"]]
    return "\n".join(lines)


def interpret(profile: dict) -> dict:
    """Adds the LLM's part to a measured table. A candidate in no list, or in both, is undecided and is not used as a rule."""
    notes, usage = llm.ask(SYSTEM, describe(profile), TableNotes, name="profile_table")
    for r in profile["candidates"]:
        yes, no = r["id"] in notes.rules, r["id"] in notes.coincidences
        r["verdict"] = "undecided" if yes == no else "rule" if yes else "coincidence"
    return {**profile, "purpose": notes.purpose.strip(), "grain": notes.grain.strip(), "role": notes.role,
            "usage": {"model": usage.model, "input": usage.input_tokens, "output": usage.output_tokens, "seconds": usage.seconds, "cost": usage.cost}}


def source_tables(conn) -> list[str]:
    return [r[0] for r in conn.execute("""SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition AND n.nspname = ANY(%s) ORDER BY 1""", (SCHEMAS,)).fetchall()]


def rules_of(profile: dict) -> list[dict]:
    return [r for r in profile["candidates"] if r.get("verdict") == "rule"]


def load() -> dict:
    return json.loads(PROFILE_JSON.read_text(encoding="utf-8")) if PROFILE_JSON.exists() else {}


def save(profiles: dict):
    PROFILE_JSON.parent.mkdir(exist_ok=True)
    part = PROFILE_JSON.with_suffix(".part")  # an interrupted run never leaves half a file
    part.write_text(json.dumps(profiles, indent=1, ensure_ascii=False), encoding="utf-8")
    part.replace(PROFILE_JSON)
    PROFILE_MD.write_text(report(profiles), encoding="utf-8")


def report(profiles: dict) -> str:
    out = ["# Source profile", "", f"{len(profiles)} tables, {sum(len(rules_of(p)) for p in profiles.values())} rules. Written by the Profiler agent. "
           "Counts are measured by code; purpose, grain and the choice of rules come from the LLM.", ""]
    for name, p in sorted(profiles.items()):
        out += [f"## {name}", "", f"{p.get('purpose', '')}", "", f"- {p.get('grain', '')} ({p.get('role', '')}, {p['rows']:,} rows)"]
        if BLOCKED.get(name):
            out.append(f"- Hidden from the agents: {', '.join(BLOCKED[name])}")
        for r in rules_of(p):
            out.append(f"- Rule: {r['text']}" + (f". **{r['exceptions']} of {r['rows']:,} rows break it**" if r["exceptions"] else ""))
        dropped = [r["text"] for r in p["candidates"] if r.get("verdict") != "rule"]
        if dropped:
            out.append(f"- Seen in the data but not a rule: {'; '.join(dropped)}")
        out.append("")
    return "\n".join(out)


def main() -> int:
    cli = argparse.ArgumentParser(description="Profile the source tables")
    cli.add_argument("--tables", nargs="+", metavar="SCHEMA.TABLE")
    cli.add_argument("--fresh", action="store_true", help="forget earlier results")
    cli.add_argument("--no-llm", action="store_true", help="only measure")
    args = cli.parse_args()

    with connect(autocommit=True) as conn:
        tables = source_tables(conn)
        unknown = set(args.tables or []) - set(tables)
        if unknown:
            sys.exit(f"Unknown tables: {', '.join(sorted(unknown))}")
        done = {} if args.fresh else load()
        todo = args.tables or [t for t in tables if t not in done]
        if not todo:
            print(f"All {len(tables)} tables are done. Use --fresh to start again.")
        failed = 0
        for i, table in enumerate(todo, 1):
            profile = measure(conn, table)
            profile["candidates"] = find_rules(conn, profile)
            head = f"[{i}/{len(todo)}] {table:<30} {profile['rows']:>9,} rows  {len(profile['candidates']):>2} candidates"
            if args.no_llm:
                print(head)
                continue
            try:
                with tracing.trace("profiler", table, tags=["etl"]):
                    profile = interpret(profile)
            except llm.LLMError as e:
                failed += 1
                print(f"{head}  FAILED: {e}", flush=True)
                if failed >= 3 and failed == i:
                    print("Stopped: the first three tables failed.")
                    break
                continue
            done[table] = profile
            save(done)
            print(f"{head} -> {len(rules_of(profile)):>2} rules  {profile['usage']['seconds']:>5}s  {profile['grain'][:70]}", flush=True)
    tracing.flush()
    if not args.no_llm:
        rules = [r for p in done.values() for r in rules_of(p)]
        print(f"\ntables: {len(done)}/{len(tables)}   rules: {len(rules)} of {sum(len(p['candidates']) for p in done.values())} candidates   "
              f"rules with exceptions in the data: {sum(r['exceptions'] > 0 for r in rules)}   failed: {failed}")
        print(f"Report: {PROFILE_MD}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
