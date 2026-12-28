from collections import Counter
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query

from db import pool
from engine import backfill, jobs, monthly
from engine import transactions as tx

router = APIRouter(prefix="/jobs", tags=["jobs"])
COUNT_TABLES = ["acct.account_balance_daily", "acct.overdraft_usage", "ops.teller_drawer_recon", "loan.loan_payment",
                "loan.loan_prepayment", "loan.loan_delinquency", "loan.loan_status_history", "acct.account_fee", "acct.account_statement",
                "card.card_statement", "card.card_payment", "card.card_charge"]


@router.post("/daily")
def daily(day: date | None = None, days_back: int = Query(0, ge=0, le=400)):
    """Run the daily jobs for `day` (default today). days_back > 0 also runs the earlier days, oldest first.
    Safe to re-run. One transaction: if anything fails, nothing is saved."""
    end = day or tx.utc_now().date()
    out = {}
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                t = tx.load_tctx(cur)
                for i in range(days_back, -1, -1):
                    d = end - timedelta(days=i)
                    res = Counter(jobs.run_start_of_day(cur, t, d))
                    res.update(jobs.run_end_of_day(cur, d))
                    out[str(d)] = {k: v for k, v in res.items() if v}
        return out
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Daily jobs failed, nothing was saved: {type(e).__name__}: {e}")


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        out = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES}
        out["loans_by_status"] = dict(conn.execute("SELECT loan_status, count(*) FROM loan.loan_account GROUP BY 1").fetchall())
        return out


@router.post("/monthly")
def monthly_jobs(month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$", description="Month to close, like 2026-11 (default: last month)")):
    """Close a finished month: interest, fees, account and card statements. Safe to re-run. One transaction."""
    today = tx.utc_now().date()
    first = (date(int(month[:4]), int(month[5:]), 1) if month else (today.replace(day=1) - timedelta(days=1)).replace(day=1))
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                res = monthly.run_monthly(cur, tx.load_tctx(cur), first)
        return {"month": f"{first:%Y-%m}", "result": dict(res)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Monthly jobs failed, nothing was saved: {type(e).__name__}: {e}")


@router.post("/backfill")
def start_backfill(days: int = Query(180, ge=7, le=400, description="How many days of history to create"),
                   initial_customers: int = Query(150, ge=10, le=2000, description="Customers on the first day"),
                   customers_per_day: float = Query(8.0, ge=0, le=100, description="New customers per day after that"),
                   events_per_customer_per_day: float = Query(0.25, ge=0.02, le=3, description="Transactions per active customer per day"),
                   loans_per_day: float = Query(3.0, ge=0, le=50, description="Loan applications per day"),
                   scenarios_per_day: float = Query(0.8, ge=0, le=20, description="Fraud / money-laundering cases per day (0 = none)")):
    """Create history that ends the day before your first existing transaction. Runs in the background, saves day by day.
    If it stops, call this again and it resumes. Stop the live simulator first. Watch progress with GET /jobs/backfill/status."""
    try:
        backfill.start(days, initial_customers, customers_per_day, events_per_customer_per_day, loans_per_day, scenarios_per_day)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return backfill.status


@router.get("/backfill/status")
def backfill_status():
    return backfill.status