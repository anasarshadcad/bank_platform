from datetime import date

from fastapi import APIRouter, HTTPException

from db import pool
from engine import detectors

router = APIRouter(prefix="/detect", tags=["detect"])


@router.post("/run")
def run(date_from: date | None = None, date_to: date | None = None):
    """Run all fraud and AML detectors over a date range (default: all history). Then group alerts into cases, file LCTRs, and let the
    analysts work old alerts. Safe to re-run. One transaction: if anything fails, nothing is saved."""
    try:
        with pool.connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    if not date_from:
                        cur.execute("SELECT min(transaction_date) FROM txn.transaction")
                        date_from = cur.fetchone()[0]
                    if not date_to:
                        cur.execute("SELECT max(transaction_date) FROM txn.transaction")
                        date_to = cur.fetchone()[0]
                    if not date_from or not date_to:
                        raise HTTPException(status_code=400, detail="No transactions yet.")
                    return {"from": str(date_from), "to": str(date_to), **detectors.run_detection(cur, date_from, date_to)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Detection failed, nothing was saved: {type(e).__name__}: {e}")


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        with conn.cursor() as cur:
            return detectors.counts(cur)


@router.get("/evaluation")
def evaluation():
    """How good are the detectors? Compares alerts with the injected scenarios (ground truth)."""
    with pool.connection() as conn:
        with conn.cursor() as cur:
            return detectors.evaluate(cur)