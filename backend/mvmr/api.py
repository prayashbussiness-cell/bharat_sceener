"""Router for Momentum_vs_MeanReversion_Filter at /api/mvmr/* (own job state and cache)."""
import json
import logging
import os
import re
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

from backend.mvmr import engine as E

log = logging.getLogger("mvmr.api")
router = APIRouter(prefix="/api/mvmr", tags=["mvmr"])
_UNIVERSE = "nifty250"            # Nifty 250 only, by design
_lock = threading.Lock()
_job = {"status": "idle", "progress": "", "progress_pct": 0, "started": None, "finished": None, "error": None}
_STAGES = [("Loading universe", 3), ("symbols in universe", 6), ("Using cached", 60), ("Downloading", 8), ("Computing returns", 66),
           ("Strategy 1", 72), ("Strategy 2", 82), ("Assessing market regime", 92)]


def _cache():
    return os.path.join(E.DATA_DIR, "last_result_mvmr.json")


def _pct(msg):
    m = re.search(r"prices (\d+)/(\d+)", msg)
    if m and int(m.group(2)):
        return int(8 + 56 * int(m.group(1)) / int(m.group(2)))
    for k, v in _STAGES:
        if k in msg:
            return v
    return None


def _log(msg):
    p = _pct(msg)
    with _lock:
        _job["progress"] = msg
        if p is not None and p > _job["progress_pct"]:
            _job["progress_pct"] = p
    print(f"[mvmr] {msg}", flush=True)


def _worker(quality_gate=False):
    try:
        cfg = E.Cfg()
        cfg.quality_gate = quality_gate
        res = E.run_filter(_UNIVERSE, log=_log, cfg=cfg)
        os.makedirs(E.DATA_DIR, exist_ok=True)
        with open(_cache(), "w") as f:
            json.dump(res, f, default=str)
        with _lock:
            _job.update(status="done", progress="complete", progress_pct=100)
    except Exception as e:
        log.exception("mvmr run failed")
        with _lock:
            _job.update(status="error", error=f"{type(e).__name__}: {e}")
    finally:
        _job["finished"] = datetime.now(timezone.utc).isoformat()


@router.post("/run")
async def run(quality_gate: bool = False):
    with _lock:
        if _job["status"] == "running":
            return {"status": "already_running", **_job}
        _job.update(status="running", progress="starting", progress_pct=0, error=None,
                    started=datetime.now(timezone.utc).isoformat(), finished=None)
    threading.Thread(target=_worker, args=(quality_gate,), daemon=True).start()
    return {"status": "started"}


@router.get("/status")
async def status():
    return dict(_job)


@router.get("/results")
async def results():
    try:
        with open(_cache()) as f:
            return json.load(f)
    except Exception:
        raise HTTPException(404, "No completed run yet - POST /api/mvmr/run first.")


@router.get("/config")
async def config():
    c = E.Cfg()
    return {"name": "Momentum_vs_MeanReversion_Filter", "universe": _UNIVERSE,
            **{k: getattr(c, k) for k in c.__dataclass_fields__}, "horizons": [h for h, _ in E.HORIZONS]}
