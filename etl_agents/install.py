"""Creates the read-only login of the ETL agents. Safe to run again, for example after a table was added.

    cd etl_agents
    python install.py

Uses the admin login from ../simulator/.env, once. The agents' own login goes to etl_agents/.env with a random password.
"""
import os
import secrets
import sys

import psycopg
from dotenv import dotenv_values
from psycopg import sql

from etl_db import ENV_FILE, ROLE, connect, login
from source_policy import BLOCKED, SCHEMAS, allowed_columns

ADMIN_ENV = ENV_FILE.parent.parent / "simulator" / ".env"
ROLE_SETTINGS = {"default_transaction_read_only": "on", "statement_timeout": "60s", "lock_timeout": "2s", "timezone": "UTC"}


def source_columns(conn) -> dict[str, list[str]]:
    """Every source table with its columns. A partitioned table counts once, its partitions are left out."""
    return dict(conn.execute("""
        SELECT n.nspname || '.' || c.relname, array_agg(a.attname::text ORDER BY a.attnum)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition AND n.nspname = ANY(%s) GROUP BY 1 ORDER BY 1""", (SCHEMAS,)).fetchall())


def install(conn, password: str) -> dict[str, list[str]]:
    allowed = allowed_columns(source_columns(conn))
    role = sql.Identifier(ROLE)
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
        conn.execute(sql.SQL("CREATE ROLE {}").format(role))
    conn.execute(sql.SQL("ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10 PASSWORD {}")
                 .format(role, sql.Literal(password)))
    for name, value in ROLE_SETTINGS.items():
        conn.execute(sql.SQL("ALTER ROLE {} SET {} = {}").format(role, sql.Identifier(name), sql.Literal(value)))
    for schema in SCHEMAS:
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(schema), role))
        conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(sql.Identifier(schema), role))  # also removes old column grants
    for table, columns in allowed.items():
        conn.execute(sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
            sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(*table.split(".")), role))
    return allowed


def verify(conn, allowed: dict[str, list[str]]) -> list[str]:
    """Logs in as the agents and tries it: every allowed column opens, every blocked one is refused, nothing can be written."""
    def refused(query) -> bool:
        try:
            with conn.transaction():
                conn.execute(query)
        except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction):
            return True
        return False

    problems = []
    for table, columns in allowed.items():
        name = sql.Identifier(*table.split("."))
        conn.execute(sql.SQL("SELECT {} FROM {} LIMIT 1").format(sql.SQL(", ").join(map(sql.Identifier, columns)), name))
        problems += [f"{table}.{c} can be read" for c in BLOCKED.get(table, {}) if not refused(sql.SQL("SELECT {} FROM {} LIMIT 1").format(sql.Identifier(c), name))]
    for query in ("SELECT 1 FROM mart.dim_customer LIMIT 1", "SELECT 1 FROM audit.audit_log LIMIT 1", "DELETE FROM ref.channel", "CREATE TABLE ref.x (a int)"):
        if not refused(query):
            problems.append(f"was allowed: {query}")
    return problems


def main() -> int:
    admin = dotenv_values(ADMIN_ENV) or {k: os.getenv(k) for k in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")}
    if not admin.get("DB_NAME"):
        sys.exit(f"Admin login not found: {ADMIN_ENV} needs DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD.")
    new_env = not ENV_FILE.exists() and not os.getenv("ETL_DB_PASSWORD")
    env = {"DB_HOST": admin.get("DB_HOST") or "localhost", "DB_PORT": admin.get("DB_PORT") or "5432", "DB_NAME": admin["DB_NAME"], "DB_USER": ROLE,
           "DB_PASSWORD": secrets.token_urlsafe(24)} if new_env else login()
    try:
        with connect(admin) as conn:  # commits at the end, rolls everything back on an error
            allowed = install(conn, env["DB_PASSWORD"])
    except Exception as e:
        sys.exit(f"Install failed, nothing was changed in the database: {type(e).__name__}: {e}")
    if new_env:
        ENV_FILE.write_text("".join(f"{k}={v}\n" for k, v in env.items()))
        print(f"wrote {ENV_FILE} (do not commit it)")
    with connect(env, autocommit=True) as conn:
        problems = verify(conn, allowed)
    print(f"login {ROLE}: {len(allowed)} tables, {sum(map(len, allowed.values()))} columns open, {sum(map(len, BLOCKED.values()))} blocked")
    for p in problems:
        print(f"  PROBLEM {p}")
    print("FAILED" if problems else "PASSED")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
