"""FastAPI router for the Business Quality / Financial Health / Valuation screener (/api/bqfv/*).
Own job state + cache file, same async run/poll pattern as the other screeners."""
import json
import logging
import os
import re
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from backend.bqfv import engine as E
from backend.bqfv import market as M
from backend.engine_core import load_universe

log = logging.getLogger("bqfv.api")
router = APIRouter(prefix="/api/bqfv", tags=["bqfv"])
_CACHE = os.path.join(E.DATA_DIR, "last_result_bqfv.json")
_UNIVERSE = "nifty250"            # Nifty 250 only, by design
_lock = threading.Lock()
_job = {"status": "idle", "progress": "", "progress_pct": 0, "started": None, "finished": None, "error": None}
_uni_cache = {}

_STAGES = [("Loading universe", 5), ("symbols in universe", 10), ("Checking whether Yahoo", 20),
           ("Loaded", 30), ("Applying eligibility", 85), ("Scoring", 92)]


def _pct(msg):
    m = re.search(r"fundamentals (\d+)/(\d+)", msg)
    if m and int(m.group(2)):
        return int(30 + 55 * int(m.group(1)) / int(m.group(2)))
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
    print(f"[bqfv] {msg}", flush=True)


def _load():
    try:
        with open(_CACHE) as f:
            return json.load(f)
    except Exception:
        return None


def _worker():
    try:
        res = E.run_bqfv(_UNIVERSE, log=_log)
        os.makedirs(E.DATA_DIR, exist_ok=True)
        with open(_CACHE, "w") as f:
            json.dump(res, f, default=str)
        with _lock:
            _job.update(status="done", progress="complete", progress_pct=100)
    except Exception as e:
        log.exception("bqfv scan failed")
        with _lock:
            _job.update(status="error", error=f"{type(e).__name__}: {e}")
    finally:
        _job["finished"] = datetime.now(timezone.utc).isoformat()


@router.post("/run")
async def run():
    with _lock:
        if _job["status"] == "running":
            return {"status": "already_running", **_job}
        _job.update(status="running", progress="starting", progress_pct=0, error=None,
                    started=datetime.now(timezone.utc).isoformat(), finished=None)
    threading.Thread(target=_worker, daemon=True).start()
    return {"status": "started"}


@router.get("/status")
async def status():
    return dict(_job)


@router.get("/results")
async def results():
    d = _load()
    if d is None:
        raise HTTPException(404, "No completed scan yet - POST /api/bqfv/run first.")
    d = {k: v for k, v in d.items() if k != "lookup"}       # keep the payload light; lookup stays server-side
    return d


@router.get("/config")
async def config():
    cfg = E.Cfg()
    return {"universe": _UNIVERSE, "t1_min_share": cfg.t1_min_share, "t2_min_share": cfg.t2_min_share,
            "t3_min_score": cfg.t3_min_score, "min_coverage": cfg.min_coverage,
            "criteria": [{k: c[k] for k in ("key", "label", "table", "formula", "op", "thr", "unit", "w", "fin_skip", "extra")} for c in E.CRITERIA]}


def _uni():
    if "df" not in _uni_cache:
        _uni_cache["df"] = load_universe(_UNIVERSE)
    return _uni_cache["df"]


@router.get("/prices")
async def live_prices(symbols: str):
    """Latest Yahoo price (delayed ~15 min), day change % and bar date for a comma-separated symbol list."""
    syms = [s for s in (x.strip().upper() for x in symbols.split(",")) if re.fullmatch(r"[A-Z0-9&\-]{1,20}", s)][:300]
    if not syms:
        raise HTTPException(400, "No valid symbols")
    out = await run_in_threadpool(E.fetch_prices, syms)
    return {"as_of": datetime.now(timezone.utc).isoformat(), "count": len(out), "prices": out}


@router.get("/analyze/{query}")
async def analyze(query: str, peers: str | None = Query(None, description="comma-separated competitor tickers"),
                  index: str | None = Query(None, description="override Yahoo index ticker, e.g. ^CNXPHARMA")):
    uni = await run_in_threadpool(_uni)
    sym, note = M.resolve_symbol(query, uni)
    if not sym or sym not in set(uni["symbol"]):
        raise HTTPException(404, f"'{query}' is not in the Nifty 250 list this screener uses. {note or ''}".strip())
    cached = _load() or {}
    user_peers = [p.strip() for p in peers.split(",") if p.strip()] if peers else None
    try:
        out = await run_in_threadpool(M.analyze, sym, uni, cached.get("lookup"), user_peers, index,
                                      medians=cached.get("sector_medians"))
    except ValueError as e:
        raise HTTPException(502, str(e))
    out["resolve_note"] = note
    out["scan_available"] = bool(cached)
    return out
