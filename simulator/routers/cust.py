from collections import Counter
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query

from db import pool
from engine import onboarding

router = APIRouter(prefix="/cust", tags=["cust"])

COUNT_TABLES = [
    "cust.customer", "cust.customer_individual", "cust.customer_business", "cust.customer_address",
    "cust.customer_contact", "cust.customer_device", "cust.kyc_document", "cust.kyc_verification",
    "cust.customer_risk_rating", "cust.customer_segment_history", "cust.beneficiary",
    "acct.account", "acct.account_holder", "acct.account_status_history", "acct.overdraft_limit",
    "card.card", "card.card_status_history", "card.card_limit_history",
    "aml.pep_flag", "aml.sanctions_screening", "ops.rm_assignment", "txn.payee",
]


@router.post("/onboard")
def onboard(count: int = Query(10, ge=1, le=2000), spread_days: int = Query(0, ge=0, le=365)):
    """Create `count` complete customers. spread_days > 0 back-dates onboarding over that many days.
    Runs as one transaction: if anything fails, nothing is saved."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                ctx = onboarding.load_context(cur)
                by_status, by_type, accounts, cards, first, last = Counter(), Counter(), 0, 0, None, None
                for i in range(count):
                    d = date.today() - timedelta(days=onboarding.rng.randint(0, spread_days)) if spread_days else None
                    try:
                        r = onboarding.onboard_customer(cur, ctx, d)
                    except Exception as e:
                        raise RuntimeError(f"customer #{i + 1}: {type(e).__name__}: {e}") from e
                    by_status[r["status"]] += 1
                    by_type[r["type"]] += 1
                    accounts += r["accounts"]
                    cards += r["cards"]
                    first = first or r["customer_number"]
                    last = r["customer_number"]
        return {"created": count, "by_status": dict(by_status), "by_type": dict(by_type),
                "accounts": accounts, "cards": cards, "first": first, "last": last}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Onboarding failed, nothing was saved: {e}")


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES}