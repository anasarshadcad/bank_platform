"""Creates the `mart` views and the read-only role the agents log in with. Safe to re-run.

    cd chat_agents
    python marts/install.py

Uses the admin login from ../simulator/.env, once. The agents' own login goes to chat_agents/.env (a random password is
generated the first time), so the chat app never holds the admin password. Everything happens in one DB transaction.
Without that file (in Docker) the admin login comes from the environment, and the agents' password from AGENT_DB_PASSWORD.
"""
import os
import secrets
import sys
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg import sql

HERE = Path(__file__).resolve().parent
CHAT_ENV = HERE.parent / ".env"
ADMIN_ENV = HERE.parent.parent / "simulator" / ".env"
ROLE = "agent_reader"
ROLE_SETTINGS = {
    "default_transaction_read_only": "on",
    "statement_timeout": "15s",
    "lock_timeout": "2s",
    "idle_in_transaction_session_timeout": "30s",
    "search_path": "mart",
    "timezone": "UTC",  # transaction_date is a UTC date, so timestamps must be read in UTC too
}


def connect(env: dict, **extra):
    return psycopg.connect(host=env.get("DB_HOST") or "localhost", port=env.get("DB_PORT") or "5432", dbname=env.get("DB_NAME"),
                           user=env.get("DB_USER"), password=env.get("DB_PASSWORD"), connect_timeout=10, **extra)


def agent_env(admin: dict) -> dict:
    """The agents' login. Written to chat_agents/.env the first time, then reused."""
    if os.getenv("AGENT_DB_PASSWORD"):
        return {**{k: admin.get(k) for k in ("DB_HOST", "DB_PORT", "DB_NAME")}, "DB_USER": ROLE, "DB_PASSWORD": os.environ["AGENT_DB_PASSWORD"]}
    if CHAT_ENV.exists():
        env = dotenv_values(CHAT_ENV)
        if env.get("DB_USER") != ROLE or not env.get("DB_PASSWORD"):
            sys.exit(f"{CHAT_ENV} must have DB_USER={ROLE} and a DB_PASSWORD. Fix it, or delete the file and run this again.")
        return env
    env = {"DB_HOST": admin.get("DB_HOST") or "localhost", "DB_PORT": admin.get("DB_PORT") or "5432", "DB_NAME": admin["DB_NAME"],
           "DB_USER": ROLE, "DB_PASSWORD": secrets.token_urlsafe(24)}
    CHAT_ENV.write_text("".join(f"{k}={v}\n" for k, v in env.items()))
    print(f"wrote {CHAT_ENV} (do not commit it)")
    return env


def install(conn, password: str):
    foreign = conn.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                           "WHERE n.nspname = 'mart' AND c.relkind NOT IN ('v','c')").fetchall()
    if foreign:
        raise RuntimeError(f"schema mart already holds things that are not views: {[r[0] for r in foreign]}. Nothing was changed.")
    conn.execute("DROP SCHEMA IF EXISTS mart CASCADE")
    conn.execute("CREATE SCHEMA mart")
    conn.execute((HERE / "views.sql").read_text(encoding="utf-8"))

    role = sql.Identifier(ROLE)
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
        conn.execute(sql.SQL("CREATE ROLE {}").format(role))
    conn.execute(sql.SQL("ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10 PASSWORD {}")
                 .format(role, sql.Literal(password)))
    for name, value in ROLE_SETTINGS.items():
        conn.execute(sql.SQL("ALTER ROLE {} SET {} = {}").format(role, sql.Identifier(name), sql.Literal(value)))
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA mart TO {}").format(role))
    conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA mart TO {}").format(role))
    # PostgreSQL 14 and older let every user create tables in `public`; 15+ already has this off
    conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")


def main():
    admin = dotenv_values(ADMIN_ENV) or {k: os.getenv(k) for k in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")}
    if not admin.get("DB_NAME"):
        sys.exit(f"Admin login not found: {ADMIN_ENV} needs DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD.")
    env = agent_env(admin)
    try:
        with connect(admin) as conn:  # commits at the end, rolls everything back on an error
            install(conn, env["DB_PASSWORD"])
    except Exception as e:
        sys.exit(f"Install failed, nothing was changed in the database: {type(e).__name__}: {e}")
    print("mart views and role installed\n")

    sys.path.insert(0, str(HERE))
    import verify
    sys.exit(verify.main(env))


if __name__ == "__main__":
    main()
