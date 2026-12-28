"""The agents' only door to the database: a read-only login, one SELECT at a time, limited rows and time."""
import os
from pathlib import Path

from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

load_dotenv(Path(__file__).resolve().parent / ".env")

pool = ConnectionPool(
    make_conninfo(host=os.getenv("DB_HOST", "localhost"), port=os.getenv("DB_PORT", "5432"), dbname=os.getenv("DB_NAME"),
                  user=os.getenv("DB_USER"), password=os.getenv("DB_PASSWORD")),
    min_size=1, max_size=5, open=False)

MAX_ROWS = 1000


def run_select(query: str, max_rows: int = 200, timeout_ms: int = 15000) -> dict:
    """Run one SELECT and return {columns, rows, truncated}.

    Three layers: the role has SELECT on `mart` and nothing else; the DB transaction is READ ONLY; and the query is wrapped as a
    subquery and prepared, which PostgreSQL accepts only for a single SELECT (no DELETE, no SET, no second statement after a ';').
    """
    max_rows = max(1, min(max_rows, MAX_ROWS))
    wrapped = f"SELECT * FROM (\n{query.strip().rstrip(';')}\n) AS q LIMIT {max_rows + 1}"
    with pool.connection() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            cur = conn.execute(wrapped, prepare=True)
            rows = cur.fetchall()
            columns = [c.name for c in cur.description]
    return {"columns": columns, "rows": rows[:max_rows], "truncated": len(rows) > max_rows}
