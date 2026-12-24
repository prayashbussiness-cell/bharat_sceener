"""Forward scorecard: what happened to the picks logged on earlier runs (an out-of-sample accuracy check)."""
from __future__ import annotations

import pandas as pd

from backend import store
from backend.prices import download_history

LISTS = {"momentum": "Momentum top 25", "meanrev": "Mean Reversion list", "meanrev_full": "Mean Reversion full-signal only"}


def build_scorecard(downloader=None, signals: list[dict] | None = None) -> dict:
    downloader = downloader or download_history
    sigs = signals if signals is not None else store.load_signals()
    if not sigs:
        return {"runs": [], "note": "No runs logged yet. Each run saves its picks; come back after a few days or weeks."}
    syms = sorted({s["symbol"] for s in sigs})
    px = downloader([x + ".NS" for x in syms] + ["^NSEI"], period="2y")
    nifty = px.get("^NSEI")
    runs = {}
    for s in sigs:
        runs.setdefault((s["run_date"], s["list_name"]), []).append(s)
    out = []
    for (rd, ln), items in sorted(runs.items(), reverse=True):
        d0 = pd.Timestamp(rd)
        rets, rets5, rets21 = [], [], []
        for it in items:
            f = px.get(it["symbol"] + ".NS")
            if f is None or not it.get("entry_price"):
                continue
            c = f["Close"].dropna()
            after = c[c.index > d0]
            if not len(after):
                continue
            e = float(it["entry_price"])
            rets.append(float(c.iloc[-1]) / e - 1)
            if len(after) >= 5:
                rets5.append(float(after.iloc[4]) / e - 1)
            if len(after) >= 21:
                rets21.append(float(after.iloc[20]) / e - 1)
        if not rets:
            continue
        nret = None
        if nifty is not None:
            nc = nifty["Close"].dropna()
            base = nc[nc.index <= d0]
            if len(base):
                nret = float(nc.iloc[-1]) / float(base.iloc[-1]) - 1
        s = pd.Series(rets)
        days = (pd.Timestamp(px[next(iter(px))].index[-1]) - d0).days if px else None
        avg = lambda x: round(float(sum(x) / len(x)) * 100, 2) if x else None
        out.append({"run_date": rd, "list": ln, "label": LISTS.get(ln, ln), "picks": len(items), "priced": len(rets), "days_since": days,
                    "avg_return_pct": round(float(s.mean()) * 100, 2), "median_return_pct": round(float(s.median()) * 100, 2),
                    "hit_rate_pct": round(float((s > 0).mean()) * 100, 1), "best_pct": round(float(s.max()) * 100, 1),
                    "worst_pct": round(float(s.min()) * 100, 1), "after_5d_avg_pct": avg(rets5), "after_21d_avg_pct": avg(rets21),
                    "nifty_return_pct": round(nret * 100, 2) if nret is not None else None,
                    "excess_pct": round((float(s.mean()) - nret) * 100, 2) if nret is not None else None})
    return {"runs": out, "storage": store.backend_name(),
            "note": "Return = latest close vs the price logged on the run date (no costs). Short windows are noisy: judge after many runs."}
