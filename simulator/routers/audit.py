# Audit endpoints
from datetime import date

from fastapi import APIRouter, HTTPException

from db import pool
from engine import audit

router = APIRouter(prefix="/audit", tags=["audit"])


@router.post("/run")
def run(day: date | None = None):
    """Reconcile ledger, balances and the trial balance, and run all data-quality checks. `day` = the day whose daily balances are
    reconciled (default: latest day with balance rows). Results are saved in audit.reconciliation_result and audit.dq_check_result."""
    try:
        with pool.connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    return audit.run_audit(conn, cur, day)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Audit failed, nothing was saved: {type(e).__name__}: {e}")


@router.post("/install-triggers")
def install_triggers():
    """Create database triggers that write to audit.audit_log whenever a customer, account, card, loan, fraud case or AML alert changes status."""
    try:
        with pool.connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    return {"triggers_on": audit.install_triggers(cur)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not create triggers, nothing was changed: {type(e).__name__}: {e}")


@router.get("/summary")
def summary():
    with pool.connection() as conn:
        with conn.cursor() as cur:
            return audit.summary(cur)