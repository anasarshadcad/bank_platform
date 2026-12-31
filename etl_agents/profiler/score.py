"""Scores the Profiler against rules the bank's designers wrote into the database as CHECK constraints.

    cd etl_agents
    python -m profiler.score

The agent never sees these constraints: measure.py reads keys only. Two numbers matter together. Keeping every candidate would find
the most real rules but also keep every coincidence, so the score is shown next to that baseline. Tables that were looked at while the
prompt and the rule finder were written are scored apart: only the other tables say how well it does on something new.
"""
import re
import sys

from etl_db import connect
from profiler.agent import load, rules_of
from source_policy import BLOCKED, SCHEMAS

CHECKS = """SELECT n.nspname || '.' || r.relname, pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = r.relnamespace
            WHERE c.contype = 'c' AND NOT r.relispartition AND n.nspname = ANY(%s) ORDER BY 1, 2"""

TUNED_ON = {"risk.fraud_alert", "txn.transfer", "card.card", "card.card_transaction", "acct.account_statement", "card.card_statement", "loan.loan_application",
            "loan.loan_account", "txn.ledger_entry", "txn.transaction", "cust.kyc_document", "cust.kyc_verification", "acct.interest_rate_history", "ref.channel",
            "cust.customer", "aml.aml_alert", "loan.loan_payment", "ops.teller_drawer_recon", "txn.fx_transaction"}


def read_check(definition: str):
    """A CHECK constraint in the words of rules.py: (kind, columns, value). None: a kind of rule the Profiler does not look for."""
    d = re.sub(r"::(text|numeric|bpchar|character varying)", "", definition.removeprefix("CHECK "))
    d = re.sub(r"[()]", "", d).strip()
    patterns = [
        (r"(\w+) (>=?) 0", lambda m: ("sign", (m[1],), m[2])),
        (r"(?:(\w+) IS NULL OR )?(\w+) >=? (\w+)", lambda m: ("order", (m[3], m[2]), None)),
        (r"(\w+) IS NULL = (\w+) IS NULL", lambda m: ("together", tuple(sorted((m[1], m[2]))), None)),
        (r"(\w+) IS NULL <> (\w+) IS NULL", lambda m: ("exactly_one", tuple(sorted((m[1], m[2]))), None)),
        (r"(\w+) IS NOT NULL OR (\w+) IS NOT NULL", lambda m: ("at_least_one", tuple(sorted((m[1], m[2]))), None)),
        (r"(\w+) = '(\w+)' = (\w+) IS NOT NULL", lambda m: ("filled_exactly_when", (m[3], m[1]), m[2])),
        (r"(\w+) <> '(\w+)' OR (\w+) IS NOT NULL", lambda m: ("filled_when", (m[3], m[1]), m[2])),
        (r"(\w+) = '(\w+)' OR (\w+) IS NOT NULL", lambda m: ("filled_unless", (m[3], m[1]), m[2])),
        (r"(\w+) = (\w+(?: \+ \w+)+)", lambda m: ("sum", tuple(sorted([m[1], *m[2].split(" + ")])), None)),
    ]
    for pattern, make in patterns:
        m = re.fullmatch(pattern, d)
        if m and not (make(m)[0] == "order" and m[3].isdigit()):
            return make(m)
    return None


def covers(rule: dict, check: tuple) -> bool:
    """Does a rule of the Profiler say at least as much as the CHECK constraint?"""
    kind, columns, value = check
    mine = tuple(rule["columns"])
    if kind == "sign":
        return rule["kind"] == "sign" and mine == columns and (value == ">=" or rule["op"] == ">")
    if kind == "order":
        return rule["kind"] == "order" and mine == columns
    if kind == "filled_exactly_when":
        return rule["kind"] == kind and mine == columns and rule["values"] == [value]
    if kind == "filled_when":
        return rule["kind"] in ("filled_when", "filled_exactly_when") and mine == columns and value in rule["values"]
    if kind == "filled_unless":
        return rule["kind"] in ("filled_when", "filled_exactly_when") and mine == columns
    if kind == "at_least_one":
        return rule["kind"] in ("at_least_one", "exactly_one") and set(mine) == set(columns)
    return rule["kind"] == kind and tuple(sorted(mine)) == columns


def score(profiles: dict, checks: list[tuple[str, str]]) -> dict:
    in_reach, out = [], {"values": 0, "hidden": 0, "no_rows": 0, "other_kind": []}
    for table, definition in checks:
        if table not in profiles:
            continue
        hidden = [c for c in BLOCKED.get(table, {}) if re.search(rf"\b{c}\b", definition)]
        if "ARRAY[" in definition:
            out["values"] += 1  # a list of allowed values: read straight from the data, nothing to judge
        elif hidden:
            out["hidden"] += 1
        elif read_check(definition) is None:
            out["other_kind"].append(f"{table}: {definition}")
        elif not any(covers(r, read_check(definition)) for r in profiles[table]["candidates"]):
            out["no_rows"] += 1  # the table or column is empty, so there is nothing to see
        else:
            in_reach.append((table, read_check(definition), definition))
    missed = [f"{t}: {d}" for t, c, d in in_reach if not any(covers(r, c) for r in rules_of(profiles[t]))]
    return {"in_reach": len(in_reach), "found": len(in_reach) - len(missed), "missed": missed, "out_of_reach": out,
            "candidates": sum(len(p["candidates"]) for p in profiles.values()), "kept": sum(len(rules_of(p)) for p in profiles.values()),
            "undecided": sum(r["verdict"] == "undecided" for p in profiles.values() for r in p["candidates"])}


def main() -> int:
    profiles = load()
    if not profiles:
        sys.exit("No profile yet. Run: python -m profiler.agent")
    with connect(autocommit=True) as conn:
        checks = conn.execute(CHECKS, (SCHEMAS,)).fetchall()
    seconds = [p["usage"]["seconds"] for p in profiles.values()]
    print(f"tables: {len(profiles)}   model: {', '.join(sorted({p['usage']['model'] for p in profiles.values()}))}   {sum(seconds) / len(seconds):.1f}s per table")
    for title, part in (("NEW TABLES (the fair number)", {t: p for t, p in profiles.items() if t not in TUNED_ON}),
                        ("TABLES USED WHILE BUILDING", {t: p for t, p in profiles.items() if t in TUNED_ON})):
        if part:
            show(title, score(part, checks))
    return 0


def show(title: str, s: dict):
    share = f" ({100 * s['found'] / s['in_reach']:.0f}%)" if s["in_reach"] else ""
    print(f"\n{title}: {s['in_reach']} designer rules can be seen in the data")
    print(f"  Profiler         finds {s['found']}{share} and keeps {s['kept']} rules, {s['undecided']} undecided")
    print(f"  keep everything  finds {s['in_reach']} and keeps {s['candidates']} rules")
    for m in s["missed"]:
        print(f"  MISSED {m}")
    o = s["out_of_reach"]
    print(f"  not counted: {o['values']} lists of allowed values, {o['hidden']} on hidden columns, {o['no_rows']} on empty data, {len(o['other_kind'])} of another kind")


if __name__ == "__main__":
    sys.exit(main())
