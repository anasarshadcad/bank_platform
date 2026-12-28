import json

from fastapi import APIRouter, HTTPException, Query

from collections import Counter

from data import seed_data as s
from db import pool
from engine import logins
from engine import transactions as tx
from utils import skipped, table_count

router = APIRouter(prefix="/risk", tags=["risk"])
COUNT_TABLES = ["risk.fraud_rule", "risk.login_event"]


def _seed(cur):
    n = table_count(cur, "risk", "fraud_rule")
    if n:
        return {"fraud_rule": skipped(n)}
    rows = [(c, nm, t, desc, sev, json.dumps(p), s.FRAUD_RULES_FROM)
            for c, nm, t, desc, sev, p in s.FRAUD_RULES]
    cur.executemany(
        "INSERT INTO risk.fraud_rule (rule_code, rule_name, rule_type, description, severity, "
        "threshold_params, effective_from) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s)",
        rows,
    )
    return {"fraud_rule": f"inserted {len(rows)}"}


@router.post("/seed")
def seed():
    """Seed fraud rules (one-time setup data)."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                return _seed(cur)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Seed failed, nothing was saved: {e}")


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES}


@router.post("/logins")
def make_logins(count: int = Query(100, ge=1, le=20000)):
    """Generate `count` login attempts at the current time. One transaction."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                t, actors = tx.load_tctx(cur), tx.load_actors(cur)
                out = Counter()
                for _ in range(count):
                    out[logins.login(cur, t, actors.pick(), tx.utc_now()) or "skipped"] += 1
        return {"attempts": count, "result": dict(out)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Login run failed, nothing was saved: {type(e).__name__}: {e}")