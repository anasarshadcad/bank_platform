"""Takes an empty bank database (database/schema.sql is loaded) to a finished one, with history, alerts and the views for the agents.

    cd simulator
    python bootstrap.py              # 180 days of history
    python bootstrap.py --days 45    # smaller and faster

It does what README.md describes step by step. Safe to run again: history that is already there is kept, and a backfill that was
interrupted continues where it stopped. Docker and the automated tests use it too.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from db import pool
from engine import backfill, partitions
from main import seed_all
from routers import audit, detect

CHAT = Path(__file__).resolve().parent.parent / "chat_agents"


def say(text: str):
    print(text, flush=True)


def make_history(days: int, customers: int, per_day: float):
    with pool.connection() as conn:
        exists = conn.execute("SELECT EXISTS (SELECT 1 FROM txn.transaction)").fetchone()[0]
    if exists and not backfill.STATE_FILE.exists():
        return say("history: already there, kept as it is")
    backfill.start(days, customers, per_day)
    while backfill.status["state"] not in ("done", "failed"):
        time.sleep(5)
        s = backfill.status
        say(f"history: day {s.get('days_done', 0)} of {s.get('days_total', days)}")
    if backfill.status["state"] == "failed":
        sys.exit(f"The backfill stopped: {backfill.status.get('error')}. Run this again to continue.")


def for_the_agents():
    """The mart views, the read-only login and the catalog. Each runs in its own process, because both apps have a module called db."""
    subprocess.run([sys.executable, "marts/install.py"], cwd=CHAT, check=True)
    # the catalog is built with the agents' login, so the admin login of this process must not reach it
    env = {k: v for k, v in os.environ.items() if k not in ("DB_USER", "DB_PASSWORD")}
    if os.getenv("AGENT_DB_PASSWORD"):
        env |= {"DB_USER": "agent_reader", "DB_PASSWORD": os.environ["AGENT_DB_PASSWORD"]}
    subprocess.run([sys.executable, "catalog/build.py"], cwd=CHAT, env=env, check=True)


def main():
    p = argparse.ArgumentParser(description="Create the simulated bank")
    p.add_argument("--days", type=int, default=180, help="days of history")
    p.add_argument("--customers", type=int, default=150, help="customers on the first day")
    p.add_argument("--per-day", type=float, default=8.0, help="new customers per day")
    a = p.parse_args()

    started = time.perf_counter()
    pool.open()
    try:
        seed_all()
        partitions.ensure_all(max(12, a.days // 30 + 3), 3)
        say("reference data: ready")
        make_history(a.days, a.customers, a.per_day)
        detect.run(None, None)
        say("fraud and AML detection: done")
        checks = audit.run(None)
        say(f"audit: {checks['checks_run']} data quality checks, {checks['checks_by_status']}")
    finally:
        pool.close()
    for_the_agents()
    say(f"\nThe bank is ready ({time.perf_counter() - started:.0f} seconds).")


if __name__ == "__main__":
    main()
