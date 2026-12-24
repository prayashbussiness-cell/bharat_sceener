"""Small persistence layer: Supabase (REST) when configured, otherwise local JSON files.

Why: Render's free disk is wiped on every redeploy/restart, which loses last month's momentum list (NEW/HOLD),
the alert baseline and the signal log used by the forward scorecard.  Set SUPABASE_URL and SUPABASE_SERVICE_KEY
(server-side only!) and run docs/supabase_setup.sql once to keep them permanently.  Any Supabase error falls back
to the local file so the app never breaks because of storage.
"""
from __future__ import annotations

import json
import logging
import os
import threading

log = logging.getLogger("store")
_lock = threading.Lock()
last_error: str | None = None
DATA_DIR = os.environ.get("MVMR_DATA_DIR", "data")


def _dir() -> str:
    d = os.path.join(DATA_DIR, "store")
    os.makedirs(d, exist_ok=True)
    return d


def _sb():
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY") or os.environ.get("SUPABASE_KEY")
    return (url.rstrip("/"), key) if url and key else None


def backend_name() -> str:
    return "supabase" if _sb() else "local file (resets when Render redeploys)"


def _req(method: str, path: str, **kw):
    import requests
    url, key = _sb()
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json", **kw.pop("headers", {})}
    r = requests.request(method, url + "/rest/v1/" + path, headers=h, timeout=20, **kw)
    r.raise_for_status()
    return r


def _fail(e: Exception):
    global last_error
    last_error = f"{type(e).__name__}: {str(e)[:160]}"
    log.warning("Supabase store failed, using local file: %s", last_error)


def _file(name: str) -> str:
    return os.path.join(_dir(), name + ".json")


def _local_read(name: str, default):
    try:
        with open(_file(name)) as f:
            return json.load(f)
    except Exception:
        return default


def _local_write(name: str, value) -> None:
    with _lock, open(_file(name), "w") as f:
        json.dump(value, f, default=str)


# ---------------- key/value ----------------
def kv_get(key: str, default=None):
    if _sb():
        try:
            rows = _req("GET", f"kv_store?key=eq.{key}&select=value").json()
            return rows[0]["value"] if rows else default
        except Exception as e:
            _fail(e)
    return _local_read("kv_" + key, default)


def kv_set(key: str, value) -> None:
    if _sb():
        try:
            _req("POST", "kv_store", json=[{"key": key, "value": value}], headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
            return
        except Exception as e:
            _fail(e)
    _local_write("kv_" + key, value)


# ---------------- signal log ----------------
def append_signals(rows: list[dict]) -> int:
    """rows: run_date, list_name, symbol, entry_price, rank, extra.  Duplicates (same date/list/symbol) are ignored."""
    if not rows:
        return 0
    if _sb():
        try:
            _req("POST", "signal_log?on_conflict=run_date,list_name,symbol", json=rows,
                 headers={"Prefer": "resolution=ignore-duplicates,return=minimal"})
            return len(rows)
        except Exception as e:
            _fail(e)
    cur = _local_read("signal_log", [])
    seen = {(r["run_date"], r["list_name"], r["symbol"]) for r in cur}
    new = [r for r in rows if (r["run_date"], r["list_name"], r["symbol"]) not in seen]
    _local_write("signal_log", cur + new)
    return len(new)


def load_signals(limit: int = 5000) -> list[dict]:
    if _sb():
        try:
            return _req("GET", f"signal_log?select=*&order=run_date.desc&limit={limit}").json()
        except Exception as e:
            _fail(e)
    return _local_read("signal_log", [])[-limit:]
