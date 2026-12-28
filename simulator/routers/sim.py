from fastapi import APIRouter, HTTPException, Query

from engine.live_loop import simulator

router = APIRouter(prefix="/sim", tags=["sim"])


@router.post("/start")
def start(
    events_per_sec: float = Query(5.0, ge=0.1, le=200, description="Average transactions per second"),
    customers_per_min: float = Query(2.0, ge=0, le=120, description="New customers per minute"),
    loans_per_min: float = Query(0.3, ge=0, le=60, description="Loan applications per minute"),
    max_minutes: int = Query(60, ge=0, le=1440, description="Auto-stop after this many minutes (0 = never)"),
    daily_pattern: bool = Query(False, description="Follow a realistic day (quiet nights, busy lunch/evening, Toronto time)"),
):
    """Start the live simulator in the background."""
    try:
        simulator.start(events_per_sec, customers_per_min, loans_per_min, max_minutes, daily_pattern)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return simulator.status()


@router.post("/stop")
def stop():
    simulator.stop()
    return simulator.status()


@router.post("/rate")
def rate(events_per_sec: float | None = Query(None, ge=0.1, le=200), customers_per_min: float | None = Query(None, ge=0, le=120),
         loans_per_min: float | None = Query(None, ge=0, le=60)):
    """Change the speed while it is running."""
    if not simulator.running:
        raise HTTPException(status_code=409, detail="Simulator is not running.")
    simulator.set_rate(events_per_sec, customers_per_min, loans_per_min)
    return simulator.status()


@router.get("/status")
def status():
    return simulator.status()