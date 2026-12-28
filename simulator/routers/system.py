from fastapi import APIRouter, HTTPException, Query

from db import pool
from engine import backfill, partitions
from engine.live_loop import simulator

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/partitions")
def partitions_status():
    """Which partitioned tables exist and whether today's date is covered."""
    with pool.connection() as conn:
        with conn.cursor() as cur:
            return partitions.status(cur)


@router.post("/partitions/ensure")
def partitions_ensure(
    months_back: int = Query(12, ge=0, le=60),
    months_ahead: int = Query(3, ge=0, le=60),
):
    """Create any missing monthly partitions (safe to re-run)."""
    try:
        return partitions.ensure_all(months_back, months_ahead)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Partition creation failed, nothing was saved: {e}")


# tables that hold seed / reference data and survive a reset
KEEP = {"txn.gl_account", "txn.merchant", "acct.interest_rate_history", "risk.fraud_rule", "aml.aml_rule", "aml.watchlist"}
RESET_SCHEMAS = ("cust", "acct", "txn", "card", "loan", "risk", "aml", "audit")


@router.post("/reset-activity")
def reset_activity(confirm: str = Query(..., description="Type RESET to confirm")):
    """DELETES all customers, accounts, transactions, loans, cards, logins, alerts and audit rows. Keeps all seed/reference data
    (ref, ops, GL accounts, merchants, rates, fraud/AML rules, watchlist). Use it before re-running the backfill."""
    if confirm != "RESET":
        raise HTTPException(status_code=400, detail="Pass confirm=RESET")
    if simulator.running or (backfill._thread and backfill._thread.is_alive()):
        raise HTTPException(status_code=409, detail="Stop the live simulator / wait for the backfill first.")
    try:
        with pool.connection() as conn:
            rows = conn.execute("SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                "WHERE c.relkind IN ('r','p') AND NOT c.relispartition AND n.nspname = ANY(%s) ORDER BY 1, 2",
                                (list(RESET_SCHEMAS),)).fetchall()
            names = {f"{s}.{r}" for s, r in rows if f"{s}.{r}" not in KEEP} | {"ops.teller_drawer_recon"}
            # any other table that points at a table we empty (e.g. rm_assignment -> customer) must be emptied too
            rel = {oid: (f"{s}.{r}", root) for oid, s, r, root in conn.execute(
                "SELECT c.oid, n.nspname, c.relname, COALESCE((SELECT i.inhparent FROM pg_inherits i WHERE i.inhrelid = c.oid), c.oid) "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN ('r','p')").fetchall()}
            fks = {(rel[rel[a][1]][0], rel[rel[b][1]][0]) for a, b in conn.execute(
                "SELECT conrelid, confrelid FROM pg_constraint WHERE contype = 'f'").fetchall() if a in rel and b in rel and rel[a][1] in rel and rel[b][1] in rel}
            added = set()
            while True:
                more = {src for src, dst in fks if dst in names and src not in names}
                if not more:
                    break
                bad = [m for m in more if m in KEEP or m.startswith("ref.")]
                if bad:
                    raise RuntimeError(f"seed table(s) {bad} point at activity tables, cannot reset safely")
                names |= more
                added |= more
            names = sorted(names)
            conn.execute("TRUNCATE " + ", ".join(names) + " RESTART IDENTITY")
        backfill.STATE_FILE.unlink(missing_ok=True)
        return {"truncated": len(names), "also_emptied_because_linked": sorted(added), "kept": sorted(KEEP)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reset failed, nothing was deleted: {type(e).__name__}: {e}")