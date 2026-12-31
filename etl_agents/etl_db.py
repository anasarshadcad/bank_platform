"""The ETL agents' login to the bank: read-only, and only the columns source_policy.py allows."""
import os
from pathlib import Path

import psycopg
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent / ".env"
ROLE = "etl_reader"


def login() -> dict:
    """From etl_agents/.env. In CI there is no such file: then the password is ETL_DB_PASSWORD and the rest is shared."""
    if ENV_FILE.exists():
        return dotenv_values(ENV_FILE)
    return {**{k: os.getenv(k) for k in ("DB_HOST", "DB_PORT", "DB_NAME")}, "DB_USER": ROLE, "DB_PASSWORD": os.getenv("ETL_DB_PASSWORD")}


def connect(env: dict | None = None, **extra) -> psycopg.Connection:
    env = env or login()
    if not env.get("DB_NAME") or not env.get("DB_PASSWORD"):
        raise RuntimeError("No database login for the ETL agents. Run: python install.py")
    return psycopg.connect(host=env.get("DB_HOST") or "localhost", port=env.get("DB_PORT") or "5432", dbname=env["DB_NAME"],
                           user=env["DB_USER"], password=env["DB_PASSWORD"], connect_timeout=10, **extra)
