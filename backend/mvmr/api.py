"""Router for Momentum_vs_MeanReversion_Filter at /api/mvmr/* (own job states and caches)."""
import json
import logging
import os
import pickle
import re
import threading
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool

from backend import alerts, store
from backend.mvmr import backtest as BT
from backend.mvmr import engine as E
from backend.mvmr import extras as X
from backend.mvmr import scorecard as SC
from backend.prices import download_history

log = logging.getLogger("mvmr.api")
router = APIRouter(prefix="/api/mvmr", tags=["mvmr"])
_UNIVERSE = "nifty250"            # Nifty 250 only, by design
_lock = threading.Lock()
_job = {"status": "idle", "progress": "", "progress_pct": 0, "started": None, "finished": None, "error": None}
_bt = {"status": "idle", "error": None, "started": None, "finished": None}
_last_auto = {"date": None}
_STAGES = [("Loading universe", 3), ("symbols in universe", 6), ("Using cached", 60), ("Downloading", 8), ("Computing returns", 66),
           ("Strategy 1", 72), ("Strategy 2", 80), ("Assessing market regime", 86), ("Adding technical", 92)]


def _cache(name="last_result_mvmr.json"):
    return os.path.join(E.DATA_DIR, name)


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


def _worker(opts: dict | None = None):
    opts = opts or {}
    try:
        cfg = E.Cfg()
        cfg.quality_gate = bool(opts.get("quality_gate"))
        cfg.confirm_only = bool(opts.get("confirm_only"))
        if opts.get("sector_cap") is not None:
            cfg.sector_cap = int(opts["sector_cap"])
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


def _start_job(opts: dict) -> bool:
    with _lock:
        if _job["status"] == "running":
            return False
        _job.update(status="running", progress="starting", progress_pct=0, error=None,
                    started=datetime.now(timezone.utc).isoformat(), finished=None)
    threading.Thread(target=_worker, args=(opts,), daemon=True).start()
    return True


@router.post("/run")
async def run(quality_gate: bool = False, confirm_only: bool = False, sector_cap: int | None = None):
    if sector_cap is not None and not 0 <= sector_cap <= 25:
        raise HTTPException(400, "sector_cap must be between 0 and 25 (0 = off)")
    ok = _start_job({"quality_gate": quality_gate, "confirm_only": confirm_only, "sector_cap": sector_cap})
    return {"status": "started"} if ok else {"status": "already_running", **_job}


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
    return {"name": "Momentum_vs_MeanReversion_Filter", "universe": _UNIVERSE, "storage": store.backend_name(),
            "alert_channels": alerts.channels(), "schedule": os.environ.get("MVMR_SCHEDULE") or None,
            **{k: getattr(c, k) for k in c.__dataclass_fields__}, "horizons": [h for h, _ in E.HORIZONS]}


# ---------------------------------------------------------------- backtest
def _bt_worker(cost_bps: float):
    try:
        with open(os.path.join(E.DATA_DIR, E.PRICE_CACHE), "rb") as f:
            c = pickle.load(f)
        bench = download_history(["^NSEI"], period=c.get("period", "4y")).get("^NSEI")
        res = BT.run_backtests(c["data"], bench, cost_bps=cost_bps, min_turnover_cr=E.Cfg().min_turnover_cr)
        os.makedirs(E.DATA_DIR, exist_ok=True)
        with open(_cache("last_backtest_mvmr.json"), "w") as f:
            json.dump(res, f, default=str)
        with _lock:
            _bt.update(status="done", error=None)
    except FileNotFoundError:
        with _lock:
            _bt.update(status="error", error="No cached prices yet - run the filter once first.")
    except Exception as e:
        log.exception("backtest failed")
        with _lock:
            _bt.update(status="error", error=f"{type(e).__name__}: {e}")
    finally:
        _bt["finished"] = datetime.now(timezone.utc).isoformat()


@router.post("/backtest/run")
async def backtest_run(cost_bps: float = 30.0):
    if not 0 <= cost_bps <= 200:
        raise HTTPException(400, "cost_bps must be between 0 and 200")
    with _lock:
        if _bt["status"] == "running":
            return {"status": "already_running"}
        _bt.update(status="running", error=None, started=datetime.now(timezone.utc).isoformat(), finished=None)
    threading.Thread(target=_bt_worker, args=(cost_bps,), daemon=True).start()
    return {"status": "started"}


@router.get("/backtest/status")
async def backtest_status():
    return dict(_bt)


@router.get("/backtest/results")
async def backtest_results():
    try:
        with open(_cache("last_backtest_mvmr.json")) as f:
            return json.load(f)
    except Exception:
        raise HTTPException(404, "No backtest yet - POST /api/mvmr/backtest/run (after one filter run).")


# ---------------------------------------------------------------- scorecard + alerts
@router.get("/scorecard")
async def scorecard():
    return await run_in_threadpool(SC.build_scorecard)


@router.get("/alerts/status")
async def alerts_status():
    return {"channels": alerts.channels(), "storage": store.backend_name(), "schedule": os.environ.get("MVMR_SCHEDULE") or None,
            "how_to": "Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID and/or SMTP_HOST + ALERT_EMAIL_TO (see README)."}


@router.post("/alerts/test")
async def alerts_test():
    if not alerts.channels():
        raise HTTPException(400, "No alert channel configured.")
    return {"sent": await run_in_threadpool(alerts.send, "Test alert from your Momentum / Mean Reversion screener.", "Screener test alert")}


# ---------------------------------------------------------------- optional daily schedule (weekdays, IST)
def start_scheduler(poll_seconds: int = 60):
    """Set MVMR_SCHEDULE=16:30 to auto-run after market close.  Works only while the Render instance is awake;
    on the free tier use an external cron (e.g. cron-job.org) that calls POST /api/mvmr/run instead."""
    hhmm = os.environ.get("MVMR_SCHEDULE")
    if not hhmm:
        return None

    def loop():
        while True:
            try:
                if X.due(datetime.now(timezone.utc), hhmm, _last_auto["date"]):
                    _last_auto["date"] = datetime.now(X.IST).strftime("%Y-%m-%d")
                    _start_job({})
            except Exception:
                log.exception("scheduler tick failed")
            time.sleep(poll_seconds)
    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t
