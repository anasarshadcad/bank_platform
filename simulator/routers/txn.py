import random
from datetime import date

from fastapi import APIRouter, HTTPException, Query

from data import ops_data as o
from data import seed_data as s
from db import pool
from engine import transactions as tx
from utils import skipped, table_count

router = APIRouter(prefix="/txn", tags=["txn"])
COUNT_TABLES = ["txn.gl_account", "txn.merchant", "txn.payee", "txn.transaction", "txn.ledger_entry",
                "txn.transfer", "txn.bill_payment", "card.card_transaction"]


# ---------- one-time seed (Step 4) ----------
def build_merchant_rows(city_weights, rng):
    """city_weights: list of (city_id, weight)."""
    ids = [c for c, _ in city_weights]
    weights = [w for _, w in city_weights]
    rows, n = [], 0
    for mcc, count in s.MERCHANTS_PER_MCC.items():
        for _ in range(count):
            n += 1
            name = rng.choice(s.MERCHANT_TEMPLATES[mcc]).format(w=rng.choice(s.BRAND_WORDS))
            rows.append((f"MID{n:09d}", name, mcc, rng.choices(ids, weights=weights)[0]))
    return rows


def _seed(cur):
    rng = random.Random(42)
    result = {}

    n = table_count(cur, "txn", "gl_account")
    if n:
        result["gl_account"] = skipped(n)
    else:
        cur.executemany(
            "INSERT INTO txn.gl_account (gl_code, gl_name, gl_type, parent_gl_account_id) "
            "VALUES (%s,%s,%s,(SELECT gl_account_id FROM txn.gl_account WHERE gl_code=%s))",
            list(s.GL_ACCOUNTS),
        )
        result["gl_account"] = f"inserted {len(s.GL_ACCOUNTS)}"

    n = table_count(cur, "txn", "merchant")
    if n:
        result["merchant"] = skipped(n)
    else:
        cur.execute(
            "SELECT c.city_id, c.city_name, p.country_code FROM ref.city c "
            "JOIN ref.province p ON p.province_id = c.province_id"
        )
        weights = []
        for city_id, name, country in cur.fetchall():
            if country == "CA":
                weights.append((city_id, o.CITY_BRANCHES.get(name, (None, 1))[1]))
            else:
                weights.append((city_id, 1.5))  # US cities, for foreign merchants
        rows = build_merchant_rows(weights, rng)
        cur.executemany(
            "INSERT INTO txn.merchant (merchant_external_id, merchant_name, mcc_code, city_id) "
            "VALUES (%s,%s,%s,%s)",
            rows,
        )
        result["merchant"] = f"inserted {len(rows)}"
    return result


@router.post("/seed")
def seed():
    """Seed GL accounts and merchants (one-time setup data)."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                return _seed(cur)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Seed failed, nothing was saved: {e}")


# ---------- transactions (Step 7) ----------
@router.post("/fund-new-accounts")
def fund_new_accounts():
    """Opening deposit for every account that has never had a transaction."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                return {"funded_accounts": tx.fund_new_accounts(cur, tx.load_tctx(cur))}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Funding failed, nothing was saved: {type(e).__name__}: {e}")


@router.post("/payroll")
def payroll(day: date | None = None):
    """Pay salaries and pensions due on `day` (default today, UTC). Safe to re-run."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                t = tx.load_tctx(cur)
                return {"day": str(day or tx.utc_now().date()),
                        "paid": tx.run_payroll(cur, t, tx.load_actors(cur), day or tx.utc_now().date())}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Payroll failed, nothing was saved: {type(e).__name__}: {e}")


@router.post("/simulate")
def simulate(events: int = Query(100, ge=1, le=20000)):
    """Run `events` random events (purchases, ATM, transfers, bills, deposits) at the current time.
    New accounts are funded first. One transaction: if anything fails, nothing is saved."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                t = tx.load_tctx(cur)
                funded = tx.fund_new_accounts(cur, t)
                actors = tx.load_actors(cur)
                result = tx.run_random_events(cur, t, actors, events)
        return {"funded_accounts": funded, "events": events, "result": dict(result)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Simulation failed, nothing was saved: {type(e).__name__}: {e}")


@router.get("/reconcile")
def reconcile():
    """Integrity checks. Every number should be 0."""
    q = {
        "unbalanced_transactions": """SELECT count(*) FROM (SELECT 1 FROM txn.ledger_entry GROUP BY transaction_id, transaction_date
            HAVING sum(CASE WHEN entry_type = 'DEBIT' THEN amount ELSE -amount END) <> 0) x""",
        "accounts_where_balance_differs_from_ledger": """SELECT count(*) FROM acct.account a LEFT JOIN (
            SELECT account_id, sum(CASE WHEN entry_type = 'CREDIT' THEN amount ELSE -amount END) s
            FROM txn.ledger_entry WHERE account_id IS NOT NULL GROUP BY 1) l ON l.account_id = a.account_id
            WHERE a.current_balance <> COALESCE(l.s, 0)""",
        "posted_transactions_without_ledger": """SELECT count(*) FROM txn.transaction t WHERE t.transaction_status = 'POSTED'
            AND NOT EXISTS (SELECT 1 FROM txn.ledger_entry l WHERE l.transaction_id = t.transaction_id AND l.transaction_date = t.transaction_date)""",
        "accounts_beyond_their_limit": "SELECT count(*) FROM acct.account WHERE available_balance < 0",
    }
    with pool.connection() as conn:
        return {k: conn.execute(v).fetchone()[0] for k, v in q.items()}


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES}