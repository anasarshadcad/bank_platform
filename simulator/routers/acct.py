# Account endpoints
from fastapi import APIRouter, HTTPException

from data import seed_data as s
from db import pool
from utils import skipped, table_count

router = APIRouter(prefix="/acct", tags=["acct"])
TABLES = ["interest_rate_history"]


def build_rate_rows(product_ids):
    """product_ids: dict product_code -> product_id. Two periods per tier: old (closed) and current."""
    rows = []
    for code, plans in s.RATE_PLAN.items():
        pid = product_ids[code]
        for rate_type, tiers in plans:
            delta = s.OLD_RATE_DELTA[rate_type]
            for tmin, tmax, rate in tiers:
                rows.append((pid, rate_type, round(rate + delta, 4), tmin, tmax,
                             s.OLD_PERIOD[0], s.OLD_PERIOD[1], False))
                rows.append((pid, rate_type, rate, tmin, tmax, s.CURRENT_FROM, None, True))
    return rows


def _seed(cur):
    n = table_count(cur, "acct", "interest_rate_history")
    if n:
        return {"interest_rate_history": skipped(n)}
    cur.execute("SELECT product_code, product_id FROM ref.product")
    rows = build_rate_rows(dict(cur.fetchall()))
    cur.executemany(
        "INSERT INTO acct.interest_rate_history (product_id, rate_type, annual_rate, tier_min_balance, "
        "tier_max_balance, valid_from, valid_to, is_current) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        rows,
    )
    return {"interest_rate_history": f"inserted {len(rows)}"}


@router.post("/seed")
def seed():
    """Seed interest rate history (one-time setup data)."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                return _seed(cur)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Seed failed, nothing was saved: {e}")


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        return {t: conn.execute(f"SELECT count(*) FROM acct.{t}").fetchone()[0] for t in TABLES}