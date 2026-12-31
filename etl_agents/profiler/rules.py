"""Finds rules that hold in the data, such as "closed_date is filled exactly when account_status is CLOSED".

Code lists every candidate that fits the rows and counts its exceptions. Many of them are coincidences ("reviewed_at is on or
after login_event_at" for two unrelated events), and only someone who understands banking can tell. That judgement is the LLM's job
(agent.py). It picks from this list, so it cannot invent a rule or a column that does not exist.
"""
from itertools import combinations, product

from psycopg import sql

MIN_ROWS = 5            # fewer rows than this prove nothing
MAX_EXCEPTIONS = 0.01   # a rule broken by up to 1% of the rows is kept as a possible data error
SAMPLE = 400


def find_rules(conn, profile: dict) -> list[dict]:
    table, rows = sql.Identifier(*profile["table"].split(".")), profile["rows"]
    if rows < MIN_ROWS:
        return []
    keys = {c for link in profile["links"] for c in link["columns"]} | set(profile["primary_key"])
    cols = [c for c in profile["columns"] if c["empty"] < rows]  # a column that is always empty says nothing
    rules = _sign(cols, keys) + _order(cols) + _filled_pairs(cols, rows) + _filled_when(conn, table, cols, rows) + _sums(conn, table, cols, keys)
    return _count(conn, table, rules)


def _rule(kind, text, columns, breaks, applies="TRUE", **more):
    """breaks and applies are SQL conditions on one row: does the rule say anything about this row, and is it broken there?"""
    return {"kind": kind, "text": text, "columns": columns, "applies": applies, "breaks": breaks, **more}


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sign(cols, keys):
    found = []
    for c in cols:
        if c["kind"] == "number" and c["name"] not in keys and not c["name"].endswith("_id") and float(c["min"]) >= 0:
            op = ">" if float(c["min"]) > 0 else ">="
            found.append(_rule("sign", f"{c['name']} {op} 0", [c["name"]], f"NOT {q(c['name'])} {op} 0", f"{q(c['name'])} IS NOT NULL", op=op))
    return found


def _order(cols):
    times = [c["name"] for c in cols if c["kind"] == "time" and c["name"] not in ("created_at", "updated_at")]
    return [_rule("order", f"{b} is on or after {a}", [a, b], f"{q(a)} > {q(b)}", f"{q(a)} IS NOT NULL AND {q(b)} IS NOT NULL")
            for x, y in combinations(times, 2) for a, b in ((x, y), (y, x))]


def _sometimes_empty(cols, rows):
    """Columns where being empty means something. A column with three empty cells in a thousand has a few gaps, not a rule."""
    return [c["name"] for c in cols if rows * MAX_EXCEPTIONS < c["empty"] < rows]


def _filled_pairs(cols, rows):
    some = _sometimes_empty(cols, rows)
    found = []
    for a, b in combinations(some, 2):
        ea, eb = f"{q(a)} IS NULL", f"{q(b)} IS NULL"
        found.append(_rule("together", f"{a} and {b} are both filled or both empty", [a, b], f"({ea}) <> ({eb})"))
        found.append(_rule("exactly_one", f"exactly one of {a} and {b} is filled", [a, b], f"({ea}) = ({eb})"))
        found.append(_rule("at_least_one", f"at least one of {a} and {b} is filled", [a, b], f"{ea} AND {eb}"))
    return found


def _filled_when(conn, table, cols, rows):
    """A category decides whether another column is filled: closed_date and the status CLOSED."""
    some = _sometimes_empty(cols, rows)
    found = []
    for c in cols:
        if len(c.get("values", [])) < 2 or c["empty"] or not some:
            continue
        counts = conn.execute(sql.SQL("SELECT {}::text, count(*), {} FROM {} GROUP BY 1").format(
            sql.Identifier(c["name"]), sql.SQL(", ").join(sql.SQL("count({})").format(sql.Identifier(s)) for s in some), table)).fetchall()
        for i, s in enumerate(some):
            always = sorted(v[0] for v in counts if v[2 + i] >= v[1] * (1 - MAX_EXCEPTIONS))
            never = sorted(v[0] for v in counts if v[2 + i] <= v[1] * MAX_EXCEPTIONS)
            if not always or len(always) == len(counts):
                continue
            inside = f"{q(c['name'])}::text IN ({', '.join(map(lit, always))})"
            names = " or ".join(always)
            if len(always) + len(never) == len(counts):
                found.append(_rule("filled_exactly_when", f"{s} is filled exactly when {c['name']} is {names}", [s, c["name"]],
                                   f"({q(s)} IS NOT NULL) <> ({inside})", values=always))
            else:
                found.append(_rule("filled_when", f"{s} is always filled when {c['name']} is {names}", [s, c["name"]], f"{q(s)} IS NULL", inside, values=always))
    return found


def _sums(conn, table, cols, keys):
    """Amounts that add up: closing_balance = opening_balance + total_credits - total_debits. Searched on a sample, then counted on all rows."""
    amounts = [c["name"] for c in cols if c["kind"] == "number" and c["type"].startswith("numeric") and c["name"] not in keys and c["empty"] == 0 and c["distinct"] > 1][:10]
    if len(amounts) < 3:
        return []
    sample = conn.execute(sql.SQL("SELECT DISTINCT {} FROM {} LIMIT {}").format(sql.SQL(", ").join(map(sql.Identifier, amounts)), table, sql.Literal(SAMPLE))).fetchall()
    if len(sample) < MIN_ROWS:
        return []
    found, seen = [], []
    for size in (3, 4, 5):
        for idx in combinations(range(len(amounts)), size):
            if any(s <= set(idx) for s in seen) or any(sum(1 for r in sample if r[i]) < MIN_ROWS for i in idx):
                continue
            for signs in product((1, -1), repeat=size - 1):
                signs = (1, *signs)
                if all(s == 1 for s in signs) or any(sum(s * r[i] for s, i in zip(signs, idx)) for r in sample):
                    continue
                seen.append(set(idx))
                found.append(_sum_rule([amounts[i] for i in idx], signs))
                break
    return found


def _sum_rule(names, signs):
    """a - b - c = 0 reads better as a = b + c: put the side with one column first."""
    if signs.count(1) != 1 and signs.count(-1) == 1:
        signs = tuple(-s for s in signs)
    total = max((n for n, s in zip(names, signs) if s == 1), key=lambda n: any(w in n for w in ("closing", "total", "difference", "variance", "amount")))
    plus = [n for n, s in zip(names, signs) if s == -1]
    minus = [n for n, s in zip(names, signs) if s == 1 and n != total]
    text = " + ".join(plus) + "".join(f" - {n}" for n in minus)
    return _rule("sum", f"{total} = {text}", [total, *plus, *minus], f"{q(total)} <> " + " + ".join(map(q, plus)) + "".join(f" - {q(n)}" for n in minus))


def _count(conn, table, rules) -> list[dict]:
    """Counts on every row where a rule applies and where it is broken, and keeps the ones that (nearly) always hold."""
    kept = []
    for i in range(0, len(rules), 200):
        part = rules[i:i + 200]
        numbers = conn.execute(sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(
            sql.SQL(f"count(*) FILTER (WHERE {r['applies']}), count(*) FILTER (WHERE ({r['applies']}) AND ({r['breaks']}))") for r in part), table)).fetchone()
        for r, applies, broken in zip(part, numbers[::2], numbers[1::2]):
            if applies >= MIN_ROWS and broken <= applies * MAX_EXCEPTIONS:
                kept.append({**r, "rows": applies, "exceptions": broken})
    stronger = {frozenset(r["columns"]) for r in kept if r["kind"] == "exactly_one"}
    kept = [r for r in kept if not (r["kind"] == "at_least_one" and frozenset(r["columns"]) in stronger)]
    return [{"id": i, **r} for i, r in enumerate(kept, 1)]
