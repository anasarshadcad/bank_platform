"""What a warehouse table can be made of. Code works out every join that keeps one row per row of the main table, so the LLM only
chooses columns from a list and can never cause a double count.

Every source table gets one decision: "dimension" or "fact" (a warehouse table of its own), "fold" (its columns move into the tables
that use it), or "skip".
"""
from collections import Counter

from psycopg import sql

DECISIONS = ("dimension", "fact", "fold", "skip")
TECHNICAL = {"created_at", "updated_at", "created_by", "updated_by"}
GENERIC = {"description", "symbol", "added_date", "removed_date", "assigned_from", "assigned_to"}  # say nothing without the name of their table
MAX_HOPS = 4
SMALL_LOOKUP = 100  # rows


def model_name(table: str, decision: str) -> str:
    return {"dimension": "dim_", "fact": "fct_"}[decision] + table.split(".")[1]


def is_model(decisions: dict, table: str) -> bool:
    return decisions.get(table, {}).get("decision") in ("dimension", "fact")


def is_folded(decisions: dict, table: str) -> bool:
    return decisions.get(table, {}).get("decision") == "fold"


# ---------- tables with one row per parent ----------
def one_per_parent(conn, profiles: dict) -> dict[str, list[dict]]:
    """{parent: [{table, columns, to_columns, where}]}: child tables that add at most one row to each row of the parent, perhaps after a
    filter such as is_current or holder_role = 'PRIMARY'. Tested on the data, because the schema does not say it."""
    found = {}
    for table, p in profiles.items():
        for link in p["links"] if p["rows"] else []:
            parent = profiles.get(link["to"])
            # verified_by_employee_id does not make a row a detail of the employee, customer_id makes it a detail of the customer
            if not parent or link["to"] == table or link["to_columns"] != parent["primary_key"] or link["columns"] != link["to_columns"]:
                continue
            where = _filter_to_one(conn, p, link["columns"])
            if where is not None:
                found.setdefault(link["to"], []).append({"table": table, "columns": link["columns"], "to_columns": link["to_columns"], "where": where})
    return found


MAIN_ONE = {"PRIMARY", "MAIN", "DEFAULT", "CURRENT"}


def _filter_to_one(conn, p: dict, key: list[str]) -> list[list] | None:
    """The filter that leaves one row per key and still covers at least 95% of the keys. []: none needed. None: there is no such filter."""
    if p["primary_key"] == key or key in p["unique"]:
        return []
    categories = [c for c in p["columns"] if len(c.get("values", [])) > 1 and c["name"] not in key]
    if any(c["name"] == "is_current" for c in p["columns"]):
        current = ["is_current", "=", "true"]
        tries = [[current]] + [[current, [c["name"], "<>", v]] for c in categories for v in c["values"][:4]]  # the current address that is not the mailing address
    elif p["role"] == "history":
        return None  # one row so far, but the next change adds a second
    else:
        tries = [[]] + [[[c["name"], "=", v]] for c in categories for v in c["values"] if v in MAIN_ONE]
    name, keys = sql.Identifier(*p["table"].split(".")), sql.SQL(", ").join(map(sql.Identifier, key))
    parts = []
    for where in tries:
        test = sql.SQL(" AND ").join(condition(None, w) for w in where) if where else sql.SQL("TRUE")
        parts.append(sql.SQL("count(*) FILTER (WHERE {t}), count(DISTINCT ({k})) FILTER (WHERE {t})").format(t=test, k=keys))
    row = conn.execute(sql.SQL("SELECT count(DISTINCT ({})), {} FROM {}").format(keys, sql.SQL(", ").join(parts), name)).fetchone()
    for where, rows, different in zip(tries, row[1::2], row[2::2]):
        if rows == different and different >= 0.95 * row[0] > 0:
            return where
    return None


def condition(alias: str | None, where: list) -> sql.Composed:
    column, op, value = where
    return sql.SQL("{}::text {} {}").format(sql.Identifier(*([alias] if alias else []), column), sql.SQL({"=": "=", "<>": "<>"}[op]), sql.Literal(value))


def events_lost(conn, profiles: dict, singles: dict) -> dict[str, int]:
    """{table of events: how many of its rows disappear when it is folded}. Folding loan applications into loans would lose every rejected one."""
    lost = {}
    children = {c["table"] for cs in singles.values() for c in cs}  # these are folded along their own key, so no row can be missed
    for t, p in profiles.items():
        details = {c["table"] for c in singles.get(t, [])}  # a credit check is a detail of the application, not a place to fold it into
        users = [(o, k) for o, q in profiles.items() if o != t and o not in details and q["rows"] for k in q["links"] if k["to"] == t]
        if p["role"] != "event" or t in children or not p["rows"]:
            continue
        used = max((conn.execute(sql.SQL("SELECT count(DISTINCT ({})) FROM {} WHERE {} IS NOT NULL").format(
            sql.SQL(", ").join(map(sql.Identifier, k["columns"])), sql.Identifier(*o.split(".")), sql.Identifier(k["columns"][0]))).fetchone()[0] for o, k in users), default=0)
        if used < p["rows"]:
            lost[t] = p["rows"] - used
    return lost


def options(profiles: dict, singles: dict) -> dict[str, list[str]]:
    """The decisions that are possible for each table. An empty one is skipped until it has data."""
    pointed_at = {k["to"] for t, p in profiles.items() if p["rows"] for k in p["links"] if k["to"] != t} | {c["table"] for cs in singles.values() for c in cs}
    return {t: ["skip"] if not p["rows"] else [d for d in DECISIONS if d != "fold" or t in pointed_at] for t, p in profiles.items()}


def house_rules(profiles: dict, possible: dict, lost: dict) -> dict[str, list[str]]:
    """What the LLM may choose from. A person can overrule both rules.
    1. A small lookup list gets no table of its own: an analyst should not need a join to read the name of a currency.
    2. Events are not folded when that would lose some of them."""
    choices = {}
    for t, o in possible.items():
        small = profiles[t]["role"] == "reference" and profiles[t]["rows"] <= SMALL_LOOKUP and "fold" in o
        choices[t] = [d for d in o if (d in ("fold", "skip") if small else d != "fold" or t not in lost)]
    return choices


# ---------- the columns one warehouse table can have ----------
def available(profiles: dict, decisions: dict, singles: dict, main: str) -> tuple[list[dict], list[dict]]:
    """(columns, joins) for a warehouse table with one row per row of `main`. A column with fixed=True is always part of it."""
    _, all_joins = _available(profiles, decisions, singles, main, set())
    seen = Counter(j["table"] for j in all_joins)
    return _available(profiles, decisions, singles, main, {t for t, n in seen.items() if n > 1})


def _available(profiles: dict, decisions: dict, singles: dict, main: str, often: set) -> tuple[list[dict], list[dict]]:
    """often: tables that are reached along several ways. They are named after the way, so that nobody takes the country of the passport for the address."""
    joins, columns, names = [], [], set()
    fixed = set(profiles[main]["primary_key"]) | {c for k in profiles[main]["links"] if is_model(decisions, k["to"]) for c in k["columns"]}
    folded_keys = {c for k in profiles[main]["links"] if is_folded(decisions, k["to"]) for c in k["columns"] if c.endswith("_id")}
    for c in profiles[main]["columns"]:
        if c["name"] not in TECHNICAL and c["name"] not in folded_keys - fixed:
            columns.append({"name": c["name"], "from": "main", "column": c["name"], "source": main, "type": c["type"], "fixed": c["name"] in fixed})
            names.add(c["name"])

    aliases = {"main"}
    in_tables = Counter(c["name"] for p in profiles.values() for c in p["columns"])

    def new_name(alias: str, column: str) -> str:
        """city_name says enough. interest_rate exists in several tables, so it becomes overdraft_limit_interest_rate."""
        if alias.split("_")[-1] == column.split("_")[0]:
            return "_".join([*alias.split("_")[:-1], column])  # aml_rule + rule_code = aml_rule_code
        return f"{alias}_{column}"

    def add_join(left: str, table: str, on: list, where: list, prefer: str, one: bool = False) -> str:
        alias, n = prefer if prefer not in aliases else f"{left}_{prefer}", 2
        while alias in aliases:
            alias, n = f"{prefer}_{n}", n + 1
        aliases.add(alias)
        joins.append({"alias": alias, "table": table, "left": left, "on": on, "where": where, "one_per_parent": one})
        return alias

    def add_columns(alias: str, table: str, used: set, only: list | None = None, one: bool = False):
        noun = table.split(".")[1]
        to_dims = {c for k in profiles[table]["links"] if is_model(decisions, k["to"]) and k["to"] != main for c in k["columns"]}
        links = {c for k in profiles[table]["links"] for c in k["columns"] if c.endswith("_id")} - to_dims
        for c in profiles[table]["columns"]:
            if c["name"] in TECHNICAL | used | {"is_current"} or (c["name"] in links | set(profiles[table]["primary_key"]) if only is None else c["name"] not in only):
                continue
            key = c["name"] in to_dims or only is not None
            if key and c["name"] in names:
                continue  # the customer of the application is the customer of the loan
            name = c["name"] if key or (in_tables[c["name"]] < 2 and alias == noun and c["name"] not in GENERIC) else new_name(alias, c["name"])
            if name not in names:
                names.add(name)
                columns.append({"name": name, "from": alias, "column": c["name"], "source": table, "type": c["type"], "fixed": one and c["name"] in to_dims})

    def walk(alias: str, table: str, hops: int, seen: tuple):
        links = [k for k in profiles[table]["links"] if k["to"] in profiles and k["to"] not in seen]
        for k in links:
            on, noun = [list(pair) for pair in zip(k["columns"], k["to_columns"])], k["to"].split(".")[1]
            twice = sum(x["to"] == k["to"] for x in links) > 1  # from_account_id and to_account_id both lead to acct.account
            prefer = k["columns"][0].removesuffix("_id").removesuffix("_code") if twice else f"{alias}_{noun}" if k["to"] in often and alias != "main" else noun
            if is_folded(decisions, k["to"]) and hops < MAX_HOPS:
                new = add_join(alias, k["to"], on, [], prefer)
                add_columns(new, k["to"], set(k["to_columns"]))
                walk(new, k["to"], hops + 1, (*seen, k["to"]))
            elif hops == 0 and is_model(decisions, k["to"]) and not twice:
                # keys of the parent's own parents, for example the customer of a card transaction, which is only known through the card
                extra = [c for x in profiles[k["to"]]["links"] if decisions.get(x["to"], {}).get("decision") == "dimension" and x["to"] not in (*seen, k["to"]) and len(x["columns"]) == 1
                         for c in x["columns"] if c not in names]
                if extra:
                    add_columns(add_join(alias, k["to"], on, [], prefer), k["to"], set(), only=extra)
        for child in singles.get(table, []) if hops < MAX_HOPS else []:
            if is_folded(decisions, child["table"]) and child["table"] not in seen:
                on = [list(pair) for pair in zip(child["to_columns"], child["columns"])]
                new = add_join(alias, child["table"], on, child["where"], child["table"].split(".")[1], one=True)
                add_columns(new, child["table"], set(child["columns"]) | {w[0] for w in child["where"]}, one=True)
                walk(new, child["table"], hops + 1, (*seen, child["table"]))

    walk("main", main, 0, (main,))
    return columns, joins


def needed_joins(joins: list[dict], columns: list[dict]) -> list[dict]:
    """Only the joins that a chosen column needs, with the joins that lead there."""
    need = {c["from"] for c in columns}
    for j in reversed(joins):  # a join always comes after the one it starts from
        if j["alias"] in need:
            need.add(j["left"])
    return [j for j in joins if j["alias"] in need]


def select(model: dict, what: sql.Composable | None = None) -> sql.Composed:
    """The query behind a warehouse table."""
    what = what or sql.SQL(", ").join(sql.SQL("{}.{} AS {}").format(*map(sql.Identifier, (c["from"], c["column"], c["name"]))) for c in model["columns"])
    query = sql.SQL("SELECT {} FROM {} AS main").format(what, sql.Identifier(*model["main"].split(".")))
    for j in model["joins"]:
        on = [sql.SQL("{}.{} = {}.{}").format(*map(sql.Identifier, (j["left"], a, j["alias"], b))) for a, b in j["on"]]
        on += [condition(j["alias"], w) for w in j["where"]]
        query += sql.SQL(" LEFT JOIN {} AS {} ON {}").format(sql.Identifier(*j["table"].split(".")), sql.Identifier(j["alias"]), sql.SQL(" AND ").join(on))
    return query


def check_rows(conn, model: dict, rows: int) -> str | None:
    """Runs the joins on the real data: the number of rows must not change, and every column must open with the agents' login."""
    conn.execute(select(model) + sql.SQL(" LIMIT 1"))
    got = conn.execute(select(model, sql.SQL("count(*)"))).fetchone()[0]
    return None if got == rows else f"{model['name']} has {got:,} rows, its main table {rows:,}"
