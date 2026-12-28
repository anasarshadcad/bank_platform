from datetime import date, timedelta


def rand_date(rng, start: date, end: date) -> date:
    if end <= start:
        return start
    return start + timedelta(days=rng.randint(0, (end - start).days))


def table_count(cur, schema: str, table: str) -> int:
    cur.execute(f"SELECT count(*) FROM {schema}.{table}")
    return cur.fetchone()[0]


def skipped(n: int) -> str:
    return f"skipped ({n} rows already)"