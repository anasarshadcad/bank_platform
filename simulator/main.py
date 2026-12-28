from contextlib import asynccontextmanager

from fastapi import FastAPI

from db import pool
from engine.live_loop import simulator
from routers import acct, aml, audit, cust, detect, jobs, loan, ops, ref, risk, scenarios, sim, system, txn

SCHEMAS = ("ref", "ops", "cust", "acct", "txn", "card", "loan", "risk", "aml", "audit")


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool.open()
    yield
    simulator.stop()
    pool.close()


app = FastAPI(title="Bank Simulator", lifespan=lifespan)

app.include_router(ref.router)
app.include_router(ops.router)
app.include_router(txn.router)
app.include_router(acct.router)
app.include_router(risk.router)
app.include_router(aml.router)
app.include_router(cust.router)
app.include_router(loan.router)
app.include_router(jobs.router)
app.include_router(scenarios.router)
app.include_router(detect.router)
app.include_router(audit.router)
app.include_router(system.router)
app.include_router(sim.router)


@app.get("/health")
def health():
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT n.nspname, count(*)
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p')
              AND NOT c.relispartition
              AND n.nspname = ANY(%s)
            GROUP BY 1 ORDER BY 1
            """,
            (list(SCHEMAS),),
        ).fetchall()
    counts = dict(rows)
    return {"db": "ok", "tables_per_schema": counts, "total": sum(counts.values())}


@app.post("/seed/all")
def seed_all():
    """Run every one-time seed in dependency order. Safe to re-run (filled tables are skipped)."""
    return {
        "ref": ref.seed(),
        "ops": ops.seed(),
        "txn": txn.seed(),
        "acct": acct.seed(),
        "risk": risk.seed(),
        "aml": aml.seed(),
    }