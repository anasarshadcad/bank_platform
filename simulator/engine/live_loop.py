"""Live simulator: a background thread that keeps the bank running.

Every second (one "tick") it: onboards new customers, runs random events at the requested rate, and
once per UTC day pays salaries and creates upcoming partitions. Each event runs in its own savepoint,
so one failing event never spoils the rest of the tick.
"""
import math
import threading
import time
from collections import Counter, deque
from datetime import datetime, timedelta, timezone

from db import pool
from engine import jobs, loans, logins, monthly
from engine import onboarding as ob
from engine import partitions
from engine import transactions as tx

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("America/Toronto")
except Exception:  # tzdata missing
    LOCAL_TZ = timezone(timedelta(hours=-5))

TICK = 1.0
# relative activity by local hour (Toronto): quiet at night, peaks at lunch and early evening
HOURLY = [0.15, 0.10, 0.08, 0.08, 0.10, 0.20, 0.40, 0.80, 1.10, 1.30, 1.40, 1.50,
          1.70, 1.50, 1.40, 1.40, 1.50, 1.80, 1.90, 1.70, 1.40, 1.00, 0.60, 0.30]
HOURLY_MEAN = sum(HOURLY) / 24
MAX_CONSECUTIVE_ERRORS = 25
LOGINS_PER_EVENT = 1.2  # login attempts per transaction event (people check their app a lot)


def poisson(lam: float) -> int:
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, round(tx.rng.gauss(lam, math.sqrt(lam))))
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= tx.rng.random()
        if p <= limit:
            return k
        k += 1


class Simulator:
    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.state = "idle"
        self._reset()

    # ----- public API -----
    def start(self, events_per_sec=5.0, customers_per_min=2.0, loans_per_min=0.3, max_minutes=60, daily_pattern=False):
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RuntimeError("Simulator is already running. Use /sim/stop first (or /sim/rate to change speed).")
            self._reset()
            self.eps, self.cpm, self.lpm, self.max_minutes, self.daily_pattern = events_per_sec, customers_per_min, loans_per_min, max_minutes, daily_pattern
            self.started_at = tx.utc_now()
            self.state = "running"
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="bank-simulator", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=20)

    def set_rate(self, events_per_sec=None, customers_per_min=None, loans_per_min=None):
        if events_per_sec is not None:
            self.eps = events_per_sec
        if customers_per_min is not None:
            self.cpm = customers_per_min
        if loans_per_min is not None:
            self.lpm = loans_per_min

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive())

    def status(self):
        now = time.monotonic()
        window = [(ts, n) for ts, n in self._window if now - ts <= 10]
        actual = (sum(n for _, n in window) / max(now - window[0][0] + TICK, 1.0)) if window else 0.0
        started = self.started_at
        return {
            "running": self.running, "state": self.state,
            "started_at": started.isoformat() if started else None,
            "uptime_sec": int((tx.utc_now() - started).total_seconds()) if started and self.running else None,
            "config": {"events_per_sec": self.eps, "customers_per_min": self.cpm, "loans_per_min": self.lpm, "max_minutes": self.max_minutes,
                       "daily_pattern": self.daily_pattern},
            "events_per_sec_now": {"target": round(self.eps * self._pattern(tx.utc_now()), 2), "actual_last_10s": round(actual, 2)},
            "totals": {"events": sum(self.by_event.values()), "customers_onboarded": self.customers,
                       "logins": sum(self.by_login.values()), "loan_applications": sum(self.by_loan.values()),
                       "salaries_paid": self.payroll_paid, "by_event": dict(self.by_event),
                       "by_login": dict(self.by_login), "by_loan": dict(self.by_loan)},
            "errors": {"count": self.error_count, "consecutive": self.consecutive_errors, "last": self.last_error},
        }

    # ----- internals -----
    def _reset(self):
        self.eps, self.cpm, self.lpm, self.max_minutes, self.daily_pattern = 0.0, 0.0, 0.0, 0, False
        self.started_at = None
        self.by_event = Counter()
        self.by_login = Counter()
        self.by_loan = Counter()
        self.customers = 0
        self.payroll_paid = 0
        self.error_count = 0
        self.consecutive_errors = 0
        self.last_error = None
        self._window = deque()
        self.t = self.actors = None
        self.last_day = None
        self.last_reload = 0.0
        self.dirty = False

    def _pattern(self, now):
        return HOURLY[now.astimezone(LOCAL_TZ).hour] / HOURLY_MEAN if self.daily_pattern else 1.0

    def _note_error(self, e):
        self.error_count += 1
        self.consecutive_errors += 1
        self.last_error = f"{type(e).__name__}: {e}"[:300]
        if self.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
            raise RuntimeError(f"{MAX_CONSECUTIVE_ERRORS} errors in a row, stopping. Last: {self.last_error}")

    def _run(self):
        try:
            with pool.connection() as conn:
                with conn.cursor() as cur:
                    partitions.ensure(cur, 0, 3)
                    self.t = tx.load_tctx(cur)
                    tx.fund_new_accounts(cur, self.t)
                    self.actors = tx.load_actors(cur)
                    self.last_reload = time.monotonic()
            while not self._stop.is_set():
                t0 = time.monotonic()
                if self.max_minutes and (tx.utc_now() - self.started_at) > timedelta(minutes=self.max_minutes):
                    self.state = "stopped_time_limit"
                    return
                try:
                    done = self._tick()
                    self._window.append((t0, done))
                    while self._window and t0 - self._window[0][0] > 15:
                        self._window.popleft()
                except RuntimeError:
                    raise
                except Exception as e:  # whole tick failed (rolled back)
                    self._note_error(e)
                self._stop.wait(max(0.0, TICK - (time.monotonic() - t0)))
            self.state = "stopped"
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"[:300]
            self.state = "stopped_on_error"

    def _tick(self) -> int:
        now = tx.utc_now()
        n_events = poisson(self.eps * self._pattern(now) * TICK)
        n_new = poisson(self.cpm / 60.0 * TICK)
        n_logins = poisson(self.eps * LOGINS_PER_EVENT * self._pattern(now) * TICK)
        n_loans = poisson(self.lpm / 60.0 * TICK)
        done = 0
        with pool.connection() as conn:
            with conn.cursor() as cur:
                if self.last_day != now.date():
                    with conn.transaction():
                        partitions.ensure(cur, 0, 3)
                        self.payroll_paid += tx.run_payroll(cur, self.t, self.actors, now.date(), now)
                        jobs.run_end_of_day(cur, now.date() - timedelta(days=1))
                        jobs.run_start_of_day(cur, self.t, now.date(), now)
                        if now.day == 1:
                            monthly.run_monthly(cur, self.t, (now.date() - timedelta(days=1)).replace(day=1), now)
                    self.last_day = now.date()
                if n_new:
                    ctx = ob.load_context(cur)
                    created = 0
                    for _ in range(n_new):
                        try:
                            with conn.transaction():
                                ob.onboard_customer(cur, ctx, None)
                            created += 1
                        except Exception as e:
                            self._note_error(e)
                    if created:
                        with conn.transaction():
                            tx.fund_new_accounts(cur, self.t)
                        self.customers += created
                        self.dirty = True
                if time.monotonic() - self.last_reload > (15 if self.dirty else 60):
                    self.actors = tx.load_actors(cur)
                    self.last_reload, self.dirty = time.monotonic(), False
                weights = [e[1] for e in tx.EVENTS]
                for _ in range(n_events):
                    name, _, fn = tx.rng.choices(tx.EVENTS, weights)[0]
                    try:
                        with conn.transaction():
                            label = fn(cur, self.t, self.actors.pick(), tx.utc_now())
                        self.by_event[label or f"skipped_{name}"] += 1
                        self.consecutive_errors = 0
                        done += 1
                    except Exception as e:
                        self._note_error(e)
                for _ in range(n_logins):
                    try:
                        with conn.transaction():
                            label = logins.login(cur, self.t, self.actors.pick(), tx.utc_now())
                        self.by_login[label or "skipped_login"] += 1
                        self.consecutive_errors = 0
                    except Exception as e:
                        self._note_error(e)
                if n_loans:
                    lctx = loans.load_loan_ctx(cur)
                    for _ in range(n_loans):
                        try:
                            with conn.transaction():
                                label = loans.apply_for_loan(cur, self.t, lctx, self.actors, tx.utc_now())
                            self.by_loan[label or "skipped_loan"] += 1
                            self.consecutive_errors = 0
                        except Exception as e:
                            self._note_error(e)
        return done


simulator = Simulator()