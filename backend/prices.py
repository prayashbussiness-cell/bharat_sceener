"""Shared, defensive Yahoo daily-price downloader (Close + Volume) used by the bqfv deep-dive and the
Momentum_vs_MeanReversion_Filter.

Why it exists: yfinance returns a different column layout depending on how many tickers you ask for and
which version is installed.  Asking for ONE ticker with group_by="ticker" returns MultiIndex columns
(ticker, field) in recent versions but flat columns in older ones; the first Table 3 deep-dive version
assumed flat columns for a single ticker and silently lost every index ticker.  `frame_for` handles all layouts.
"""
from __future__ import annotations

import pandas as pd


def frame_for(data: pd.DataFrame | None, ticker: str) -> pd.DataFrame | None:
    """Extract one ticker's Close/Volume frame from any yfinance download layout."""
    if data is None or len(data) == 0:
        return None
    cols = data.columns
    try:
        if isinstance(cols, pd.MultiIndex):
            if ticker in cols.get_level_values(0):
                d = data[ticker]
            elif ticker in cols.get_level_values(1):
                d = data.xs(ticker, axis=1, level=1)
            else:
                return None
        else:
            d = data
        if "Close" not in d.columns:
            return None
        d = d.copy()
        if "Volume" not in d.columns:
            d["Volume"] = float("nan")
        d = d.dropna(subset=["Close"])
        if getattr(d.index, "tz", None) is not None:
            d.index = d.index.tz_localize(None)
        keep = [c for c in ("Close", "Volume", "High", "Low") if c in d.columns]
        return d[keep] if len(d) else None
    except Exception:
        return None


def _raw(tickers: list[str], period: str):
    import yfinance as yf
    return yf.download(tickers, period=period, interval="1d", auto_adjust=True, group_by="ticker",
                       threads=True, progress=False)


def download_history(tickers: list[str], period: str = "1y", chunk: int = 40, log=None, raw=_raw) -> dict[str, pd.DataFrame]:
    """Download daily Close+Volume for tickers in chunks; retry the misses in small groups."""
    out: dict[str, pd.DataFrame] = {}
    tickers = list(dict.fromkeys(tickers))
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        try:
            data = raw(part, period)
        except Exception:
            data = None
        for t in part:
            f = frame_for(data, t)
            if f is not None:
                out[t] = f
        if log:
            log(f"prices {min(i + chunk, len(tickers))}/{len(tickers)}")
    missing = [t for t in tickers if t not in out]
    for i in range(0, len(missing), 8):                      # second pass in small groups
        part = missing[i:i + 8]
        try:
            data = raw(part, period)
        except Exception:
            continue
        for t in part:
            f = frame_for(data, t)
            if f is not None:
                out[t] = f
    return out
