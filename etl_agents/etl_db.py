"""The two database logins of the ETL agents. Both see only the source columns that source_policy.py allows.

etl_reader   reads. Every agent uses it, except where tables are built.
etl_builder  the same, and may create tables in the schema `warehouse`. Only dbt uses it.
"""
import os
from pathlib import Path

import psycopg
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent / ".env"
ROLE, BUILDER = "etl_reader", "etl_builder"
WAREHOUSE = "warehouse"  # the schema the agents build


def login(role: str = ROLE) -> dict:
    """From etl_agents/.env. In CI there is no such file: then the password is ETL_DB_PASSWORD and the rest is shared."""
    if ENV_FILE.exists():
        env = dotenv_values(ENV_FILE)
        return env if role == ROLE else {**env, "DB_USER": BUILDER, "DB_PASSWORD": env.get("BUILDER_PASSWORD")}
    return {**{k: os.getenv(k) for k in ("DB_HOST", "DB_PORT", "DB_NAME")}, "DB_USER": role, "DB_PASSWORD": os.getenv("ETL_DB_PASSWORD")}


def connect(env: dict | None = None, **extra) -> psycopg.Connection:
    env = env or login()
    if not env.get("DB_NAME") or not env.get("DB_PASSWORD"):
        raise RuntimeError("No database login for the ETL agents. Run: python install.py")
    return psycopg.connect(host=env.get("DB_HOST") or "localhost", port=env.get("DB_PORT") or "5432", dbname=env["DB_NAME"],
                           user=env["DB_USER"], password=env["DB_PASSWORD"], connect_timeout=10, **extra)
