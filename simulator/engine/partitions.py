# Partition management helpers
"""Create missing monthly RANGE partitions for every partitioned table in the bank schemas.

The tables to handle are discovered from the database catalog, so nothing is hard-coded.
Month boundaries are created in UTC.
"""
import re
from datetime import date

from db import pool

SCHEMAS = ("ref", "ops", "cust", "acct", "txn", "card", "loan", "risk", "aml", "audit")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def month_start(d: date) -> date:
    return d.replace(day=1)


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def list_partitioned(cur):
    """[(schema, table, 'RANGE (col)'), ...] for top-level partitioned tables."""
    cur.execute(
        """
        SELECT n.nspname, c.relname, pg_get_partkeydef(c.oid)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = 'p' AND NOT c.relispartition AND n.nspname = ANY(%s)
        ORDER BY 1, 2
        """,
        (list(SCHEMAS),),
    )
    return cur.fetchall()


def list_partitions(cur, schema: str, table: str):
    """[(partition_name, bound_text, from_date|None, to_date|None)]."""
    cur.execute(
        """
        SELECT child.relname, pg_get_expr(child.relpartbound, child.oid)
        FROM pg_inherits i
        JOIN pg_class child ON child.oid = i.inhrelid
        JOIN pg_class parent ON parent.oid = i.inhparent
        JOIN pg_namespace n ON n.oid = parent.relnamespace
        WHERE n.nspname = %s AND parent.relname = %s
        ORDER BY 1
        """,
        (schema, table),
    )
    out = []
    for name, expr in cur.fetchall():
        dates = DATE_RE.findall(expr or "")
        if len(dates) >= 2:
            out.append((name, expr, date.fromisoformat(dates[0]), date.fromisoformat(dates[1])))
        else:  # DEFAULT partition or something we cannot read
            out.append((name, expr, None, None))
    return out


def status(cur, today: date | None = None):
    today = today or date.today()
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    result = {}
    for schema, table, keydef in list_partitioned(cur):
        parts = list_partitions(cur, schema, table)
        ranges = [(lo, hi) for _, _, lo, hi in parts if lo]
        result[f"{schema}.{table}"] = {
            "partition_key": keydef,
            "partitions": len(parts),
            "first_covered": min((lo for lo, _ in ranges), default=None),
            "last_covered_until": max((hi for _, hi in ranges), default=None),
            "covers_today": any(lo <= today < hi for lo, hi in ranges),
            "has_default_partition": any((e or "").strip().upper() == "DEFAULT" for _, e, _, _ in parts),
        }
    return result


def ensure(cur, months_back: int = 12, months_ahead: int = 3, today: date | None = None):
    today = today or date.today()
    first = add_months(month_start(today), -months_back)
    months = [add_months(first, i) for i in range(months_back + months_ahead + 1)]
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    report = {}
    for schema, table, keydef in list_partitioned(cur):
        key = f"{schema}.{table}"
        if not keydef.upper().startswith("RANGE"):
            report[key] = {"error": f"partition strategy is '{keydef}'; only RANGE is handled"}
            continue
        parts = list_partitions(cur, schema, table)
        ranges = [(lo, hi) for _, _, lo, hi in parts if lo]
        created, covered = [], 0
        for m in months:
            nxt = add_months(m, 1)
            if any(lo < nxt and hi > m for lo, hi in ranges):
                covered += 1
                continue
            name = f"{table}_{m:%Y_%m}"
            # schema/table/name come from the catalog, dates from date objects: safe to format
            cur.execute(
                f"CREATE TABLE IF NOT EXISTS {schema}.{name} PARTITION OF {schema}.{table} "
                f"FOR VALUES FROM ('{m.isoformat()}') TO ('{nxt.isoformat()}')"
            )
            created.append(name)
        report[key] = {"created": created, "already_covered_months": covered}
    return report


def ensure_all(months_back: int = 12, months_ahead: int = 3):
    """Open a connection and ensure partitions (used by the API and later by the live simulator)."""
    with pool.connection() as conn:
        with conn.cursor() as cur:
            return ensure(cur, months_back, months_ahead)