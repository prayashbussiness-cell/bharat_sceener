"""Best-effort extras for the Momentum/Mean-Reversion tables: NSE delivery %, results dates and news flags.
Every function degrades to 'no data' on any failure - none of them can break a run."""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import pandas as pd

NSE_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d}.csv"


def _http_get(url: str) -> str | None:
    try:
        import requests
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
                                       "Accept": "text/csv,*/*", "Referer": "https://www.nseindia.com/"}, timeout=15)
        return r.text if r.status_code == 200 and "SYMBOL" in r.text[:400].upper() else None
    except Exception:
        return None


def fetch_delivery(as_of: date, sessions: int = 5, getter=None) -> dict[str, dict]:
    """NSE bhavcopy delivery %: newest available day + average of up to `sessions` recent days. {} if unreachable."""
    getter = getter or _http_get
    per_day: list[tuple[str, dict]] = []
    d = as_of
    for _ in range(sessions + 9):
        if len(per_day) >= sessions:
            break
        if d.weekday() < 5:
            txt = getter(NSE_URL.format(d=d.strftime("%d%m%Y")))
            if txt:
                try:
                    df = pd.read_csv(io.StringIO(txt), skipinitialspace=True)
                    df.columns = [c.strip().upper() for c in df.columns]
                    df = df[df["SERIES"].astype(str).str.strip() == "EQ"]
                    vals = pd.to_numeric(df["DELIV_PER"], errors="coerce")
                    per_day.append((str(d), dict(zip(df["SYMBOL"].astype(str).str.strip(), vals))))
                except Exception:
                    pass
        d -= timedelta(days=1)
    out: dict[str, dict] = {}
    if not per_day:
        return out
    for sym, v in per_day[0][1].items():
        series = [m.get(sym) for _, m in per_day if m.get(sym) == m.get(sym) and m.get(sym) is not None]
        if v == v:
            out[sym] = {"today": round(float(v), 1), "avg5": round(sum(series) / len(series), 1) if series else None, "date": per_day[0][0]}
    return out


def _results_in_days(sym: str, today: date) -> int | None:
    import yfinance as yf
    cal = yf.Ticker(sym + ".NS").calendar
    ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
    if not ed:
        return None
    fut = []
    for x in (ed if isinstance(ed, (list, tuple)) else [ed]):
        try:
            dx = x.date() if hasattr(x, "date") and not isinstance(x, date) else x
            if dx >= today:
                fut.append(dx)
        except Exception:
            continue
    return (min(fut) - today).days if fut else None


def _neg_news(sym: str, today: date, days: int = 5) -> tuple[int, int]:
    from backend.bqfv.market import fetch_news, parse_news
    n = parse_news(fetch_news(sym), limit=10)
    cut = str(today - timedelta(days=days))
    recent = [i for i in n["items"] if (i.get("date") or "") >= cut]
    return sum(1 for i in recent if i["tone"] == "negative"), len(recent)


def fetch_row_extras(symbols: list[str], today: date | None = None, cal_fn=None, news_fn=None, workers: int = 8) -> dict[str, dict]:
    today = today or date.today()
    cal_fn, news_fn = cal_fn or _results_in_days, news_fn or _neg_news

    def one(s):
        out = {"results_in_days": None, "neg_news": None, "news_n": None}
        try:
            out["results_in_days"] = cal_fn(s, today)
        except Exception:
            pass
        try:
            neg, n = news_fn(s, today)
            out["neg_news"], out["news_n"] = neg, n
        except Exception:
            pass
        return s, out
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return dict(ex.map(one, symbols))


IST = timezone(timedelta(hours=5, minutes=30))


def due(now: datetime, hhmm: str, last_run_date: str | None) -> bool:
    """Scheduler rule: weekdays, once per day, from hh:mm IST onward."""
    try:
        h, m = (int(x) for x in hhmm.split(":"))
    except Exception:
        return False
    now = now.astimezone(IST)
    return now.weekday() < 5 and (now.hour, now.minute) >= (h, m) and last_run_date != now.strftime("%Y-%m-%d")
