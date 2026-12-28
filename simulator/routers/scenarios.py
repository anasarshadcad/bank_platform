from collections import Counter

from fastapi import APIRouter, HTTPException, Query

from db import pool
from engine import scenarios as sc
from engine import transactions as tx

router = APIRouter(prefix="/scenarios", tags=["scenarios"])


@router.post("/run")
def run(count: int = Query(5, ge=1, le=200, description="How many scenarios to inject, as if they just happened"),
        kind: str | None = Query(None, description="One of: " + ", ".join(sc.SCENARIOS) + " (default: random mix)")):
    """Inject fraud / money-laundering cases right now (times squeezed into the last hour). The history backfill already includes scenarios."""
    if kind and kind.upper() not in sc.SCENARIOS:
        raise HTTPException(status_code=400, detail=f"Unknown kind. Use one of: {', '.join(sc.SCENARIOS)}")
    out, sched = Counter(), sc.Scheduler()
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                t, actors = tx.load_tctx(cur), tx.load_actors(cur)
                conn.commit()
                for _ in range(count):
                    out.update(sched.run_now(cur, conn, t, actors, kind.upper() if kind else None))
        return {"result": dict(out), "last_error": sched.last_error}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")


@router.get("/truth")
def truth():
    """Ground truth: every scenario transaction is tagged. Step 12 detectors are measured against this."""
    with pool.connection() as conn:
        rows = conn.execute("SELECT split_part(source_system_id,'-',2) AS scenario, count(DISTINCT split_part(source_system_id,'-',3)) AS cases, "
                            "count(*) AS transactions, round(sum(amount)) AS total_amount FROM txn.transaction "
                            "WHERE source_system_id LIKE 'SCN-%' GROUP BY 1 ORDER BY 1").fetchall()
        return [{"scenario": r[0], "cases": r[1], "transactions": r[2], "total_amount": float(r[3])} for r in rows]