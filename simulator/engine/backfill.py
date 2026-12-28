"""History backfill: simulates a bank that has already been running for N days, ending the day BEFORE your first
existing transaction. That way old and new data never overlap and every account's history stays in order.

It runs oldest day first. Each day: new customers, opening deposits, salaries, random transactions, logins, loan
applications, then the daily jobs (loan instalments, card payments, daily balances). On the 1st of a month it first
closes the previous month (interest, fees, statements).

Each day is saved on its own (one transaction per day). If the connection drops, it retries and carries on from the
next unsaved day. If it still fails, call POST /jobs/backfill again: it resumes where it stopped (progress is kept in
.backfill_state.json next to main.py, and deleted when the backfill finishes).
"""
import json
import threading
import time as _time
from pathlib import Path
from collections import Counter
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

from db import pool
from engine import jobs, loans, logins, monthly, partitions, scenarios
from engine import onboarding as ob
from engine import transactions as tx
from engine.live_loop import HOURLY, poisson, simulator

UTC = timezone.utc
MAX_CONSECUTIVE_ERRORS = 50
_lock = threading.Lock()
_thread = None
status = {"state": "idle"}
STATE_FILE = Path(__file__).resolve().parent.parent / ".backfill_state.json"
RETRIES = 5


def _visible(actors: tx.Actors | None, d):
    """Only accounts (and their cards) that already exist on day d."""
    if actors is None:
        return None
    items = []
    for a in actors.items:
        accts = [x for x in a.accounts if x["opened"] <= d]
        if not accts:
            continue
        ids = {x["id"] for x in accts}
        items.append(replace(a, accounts=accts, cards=[c for c in a.cards if c["account_id"] in ids]))
    return tx.Actors(items) if items else None


def _times(d, n):
    """n random moments on day d (Toronto busy hours), oldest first."""
    hours = tx.rng.choices(range(24), HOURLY, k=n)
    return sorted(datetime.combine(d, time((h + 5) % 24, tx.rng.randint(0, 59), tx.rng.randint(0, 59)), tzinfo=UTC) for h in hours)


def _load_plan():
    try:
        plan = json.loads(STATE_FILE.read_text())
        return plan if plan.get("next_i", 0) < plan["days"] else None
    except Exception:
        return None


def _save_plan(plan):
    STATE_FILE.write_text(json.dumps(plan))


def _make_plan(days, initial_customers, customers_per_day, epc, loans_per_day, scenarios_per_day=0.8):
    with pool.connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                partitions.ensure(cur, days // 30 + 3, 3)
                cur.execute("SELECT min(transaction_date) FROM txn.transaction")
                first = cur.fetchone()[0]
    end = (first - timedelta(days=1)) if first else tx.utc_now().date() - timedelta(days=1)
    plan = {"days": days, "start": str(end - timedelta(days=days - 1)), "end": str(end), "next_i": 0,
            "initial_customers": initial_customers, "customers_per_day": customers_per_day, "epc": epc, "loans_per_day": loans_per_day, "scenarios_per_day": scenarios_per_day}
    _save_plan(plan)
    return plan


def start(days=180, initial_customers=150, customers_per_day=8.0, events_per_customer_per_day=0.25, loans_per_day=3.0, scenarios_per_day=0.8):
    global _thread
    with _lock:
        if _thread and _thread.is_alive():
            raise RuntimeError("Backfill is already running. Check GET /jobs/backfill/status.")
        if simulator.running:
            raise RuntimeError("The live simulator is running. Stop it first with POST /sim/stop.")
        plan = _load_plan()
        resumed = plan is not None
        if not plan:
            plan = _make_plan(days, initial_customers, customers_per_day, events_per_customer_per_day, loans_per_day, scenarios_per_day)
        status.clear()
        status.update({"state": "running", "resumed": resumed, "started_at": tx.utc_now().isoformat(), "days_total": plan["days"],
                       "days_done": plan["next_i"], "from": plan["start"], "to": plan["end"], "totals": {}, "errors": 0, "last_error": None})
        _thread = threading.Thread(target=_run, args=(plan,), name="backfill", daemon=True)
        _thread.start()


def _run(plan):
    total = Counter()
    for attempt in range(RETRIES):
        try:
            _work(plan, total)
            STATE_FILE.unlink(missing_ok=True)
            status["state"] = "done"
            return
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:400]
            status["last_error"] = msg
            if "OperationalError" in type(e).__name__ or "connection" in str(e).lower():
                status["state"] = f"retrying (attempt {attempt + 2} of {RETRIES})"
                _time.sleep(10)
                continue
            break
    status.update({"state": "failed", "error": status.get("last_error"),
                   "note": f"{plan['next_i']} days are saved. Call POST /jobs/backfill again to continue from the next day."})


def _work(plan, total):
    start_day = datetime.strptime(plan["start"], "%Y-%m-%d").date()
    days, initial_customers, customers_per_day = plan["days"], plan["initial_customers"], plan["customers_per_day"]
    epc, loans_per_day = plan["epc"], plan["loans_per_day"]
    errors, consecutive = status.get("errors", 0), 0
    sched = scenarios.Scheduler(plan.get("scenarios_per_day", 0.8), last_day=datetime.strptime(plan["end"], "%Y-%m-%d").date())
    status["state"] = "running"
    with pool.connection() as conn:
        with conn.cursor() as cur:
            t, ctx, lctx = tx.load_tctx(cur), ob.load_context(cur), loans.load_loan_ctx(cur)
            conn.commit()
            full, weights = None, [e[1] for e in tx.EVENTS]
            for i in range(plan["next_i"], days):
                d = start_day + timedelta(days=i)
                eod = datetime.combine(d, time(23, 59), tzinfo=UTC)
                res = Counter()
                with conn.transaction():
                    if d.day == 1 and i > 0:
                        res.update(monthly.run_monthly(cur, t, partitions.add_months(d, -1), eod))
                    created = 0
                    for _ in range(initial_customers if i == 0 else poisson(customers_per_day)):
                        try:
                            with conn.transaction():
                                ob.onboard_customer(cur, ctx, d)
                            created += 1
                            consecutive = 0
                        except Exception as e:
                            _bad(e, status)
                            errors, consecutive = errors + 1, consecutive + 1
                            if consecutive >= MAX_CONSECUTIVE_ERRORS:
                                raise RuntimeError(f"{MAX_CONSECUTIVE_ERRORS} errors in a row. Last: {status['last_error']}")
                    res["customers"] += created
                    res["opening_deposits"] += tx.fund_new_accounts(cur, t, eod, until=d)
                    if created or full is None:
                        full = tx.load_actors(cur)
                    actors = _visible(full, d)
                    if actors:
                        res["salaries"] += tx.run_payroll(cur, t, actors, d, eod)
                        n_ev = poisson(len(actors.items) * epc * (0.8 if d.weekday() >= 5 else 1.0))
                        n_lg = round(n_ev * 1.2)
                        n_ln = poisson(loans_per_day) if i >= 7 else 0
                        plan_ev = sorted([(ts, "e") for ts in _times(d, n_ev)] + [(ts, "l") for ts in _times(d, n_lg)]
                                         + [(ts, "n") for ts in _times(d, n_ln)])
                        for ts, kind in plan_ev:
                            try:
                                with conn.transaction():
                                    if kind == "e":
                                        name, _, fn = tx.rng.choices(tx.EVENTS, weights)[0]
                                        label = fn(cur, t, actors.pick(), ts) or f"skipped_{name}"
                                    elif kind == "l":
                                        label = "login_" + str(logins.login(cur, t, actors.pick(), ts))
                                    else:
                                        label = "loan_" + str(loans.apply_for_loan(cur, t, lctx, actors, ts))
                                res[label] += 1
                                consecutive = 0
                            except Exception as e:
                                if type(e).__name__ == "OperationalError":
                                    raise
                                _bad(e, status)
                                errors, consecutive = errors + 1, consecutive + 1
                                if consecutive >= MAX_CONSECUTIVE_ERRORS:
                                    raise RuntimeError(f"{MAX_CONSECUTIVE_ERRORS} errors in a row. Last: {status['last_error']}")
                    if actors and sched.per_day > 0:
                        res.update(sched.run_day(cur, conn, t, actors, d, eod))
                        if sched.last_error:
                            status["last_scenario_error"] = sched.last_error
                    res.update(jobs.run_start_of_day(cur, t, d, eod))
                    res.update(jobs.run_end_of_day(cur, d))
                plan["next_i"] = i + 1
                _save_plan(plan)
                total.update(res)
                status.update({"days_done": i + 1, "current_day": str(d), "errors": errors, "totals": dict(total)})


def _bad(e, status):
    status["last_error"] = f"{type(e).__name__}: {e}"[:300]