import threading

from fastapi import APIRouter, HTTPException, Query

from backend.macd.engine import TIMEFRAMES, scan

router = APIRouter(prefix="/api/macd")
_lock = threading.Lock()
_job = {"status": "idle", "progress": 0, "error": None, "result": None}


def _run(tf, band, direction, lookback):
    try:
        res = scan(tf, band, direction, lookback, lambda p: _job.update(progress=p))
        _job.update(status="done", result=res)
    except Exception as e:
        _job.update(status="error", error=f"{type(e).__name__}: {e}")


@router.post("/run")
def run(timeframe: str = "1wk", direction: str = Query("up", pattern="^(up|down)$"),
        band: float | None = Query(None, gt=0, le=20), lookback: int = Query(1, ge=1, le=10)):
    if timeframe not in TIMEFRAMES:
        raise HTTPException(400, "timeframe must be one of " + ", ".join(TIMEFRAMES))
    with _lock:
        if _job["status"] == "running":
            raise HTTPException(409, "A MACD scan is already running")
        _job.update(status="running", progress=0, error=None, result=None)
    band = band or TIMEFRAMES[timeframe]["band"]
    threading.Thread(target=_run, args=(timeframe, band, direction, lookback), daemon=True).start()
    return {"started": True}


@router.get("/status")
def status():
    return _job
