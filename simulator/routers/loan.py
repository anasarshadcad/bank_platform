# Loan endpoints
from fastapi import APIRouter, HTTPException, Query

from db import pool
from engine import loans
from engine import transactions as tx

router = APIRouter(prefix="/loan", tags=["loan"])
COUNT_TABLES = ["loan.loan_application", "loan.credit_check", "loan.loan_account", "loan.loan_schedule",
                "loan.collateral", "loan.guarantor", "loan.loan_status_history"]


@router.post("/apply")
def apply(count: int = Query(20, ge=1, le=1000)):
    """Run `count` loan applications (credit check, decision, schedule, disbursement). One transaction."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                t, lctx = tx.load_tctx(cur), loans.load_loan_ctx(cur)
                tx.fund_new_accounts(cur, t)
                result = loans.run_applications(cur, t, lctx, tx.load_actors(cur), count)
        return {"applications": count, "result": dict(result)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Loan run failed, nothing was saved: {type(e).__name__}: {e}")


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES}