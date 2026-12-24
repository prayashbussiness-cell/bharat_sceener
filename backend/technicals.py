"""Daily/weekly technical indicators used as *information columns* (never as screening criteria).

All functions take pandas objects with a DatetimeIndex.  A "frame" is a DataFrame with Close, Volume and (ideally)
High and Low.  When High/Low are missing, ATR and Supertrend fall back to close-to-close ranges (flagged `approx`).

Conventions (stated on the page and in the docs):
  * Supertrend(10, 3)  - ATR with Wilder smoothing, the common TradingView/Zerodha default.
  * RSI(14)            - Wilder.
  * MACD (12, 26, 9)   - histogram = MACD line - signal line.
  * Weekly 50 EMA      - EMA(50) of weekly closes (week ending Friday); the current, unfinished week uses the latest close.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def ema(s: pd.Series, span: int) -> pd.Series:
    return s.ewm(span=span, adjust=False).mean()


def rsi_wilder(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up, dn = d.clip(lower=0), -d.clip(upper=0)
    au = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = au / ad.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    out[(ad == 0) & (au > 0)] = 100.0
    return out


def _hlc(df: pd.DataFrame):
    c = df["Close"].astype(float)
    if "High" in df.columns and "Low" in df.columns and df["High"].notna().sum() > 20:
        h, l = df["High"].astype(float).fillna(c), df["Low"].astype(float).fillna(c)
        return h, l, c, False
    return c, c, c, True


def atr_wilder(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c, _ = _hlc(df)
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def supertrend(df: pd.DataFrame, period: int = 10, mult: float = 3.0) -> pd.DataFrame:
    """Returns a frame with columns `line` and `dir` (+1 green/up-trend, -1 red/down-trend)."""
    h, l, c, _ = _hlc(df)
    atr = atr_wilder(df, period)
    hl2 = (h + l) / 2
    ub, lb = (hl2 + mult * atr).to_numpy(), (hl2 - mult * atr).to_numpy()
    cc = c.to_numpy()
    n = len(cc)
    fub, flb, line, direction = ub.copy(), lb.copy(), np.full(n, np.nan), np.zeros(n, dtype=int)
    first = int(np.argmax(~np.isnan(ub))) if (~np.isnan(ub)).any() else n
    if first >= n:
        return pd.DataFrame({"line": line, "dir": direction}, index=df.index)
    direction[first] = 1 if cc[first] >= (ub[first] + lb[first]) / 2 else -1
    line[first] = flb[first] if direction[first] == 1 else fub[first]
    for i in range(first + 1, n):
        fub[i] = ub[i] if (ub[i] < fub[i - 1] or cc[i - 1] > fub[i - 1]) else fub[i - 1]
        flb[i] = lb[i] if (lb[i] > flb[i - 1] or cc[i - 1] < flb[i - 1]) else flb[i - 1]
        if direction[i - 1] == -1:
            direction[i] = 1 if cc[i] > fub[i] else -1
        else:
            direction[i] = -1 if cc[i] < flb[i] else 1
        line[i] = flb[i] if direction[i] == 1 else fub[i]
    return pd.DataFrame({"line": line, "dir": direction}, index=df.index)


def macd_hist(close: pd.Series, fast: int = 12, slow: int = 26, sig: int = 9) -> pd.DataFrame:
    m = ema(close, fast) - ema(close, slow)
    s = ema(m, sig)
    return pd.DataFrame({"macd": m, "signal": s, "hist": m - s})


def weekly_ema(close: pd.Series, span: int = 50) -> pd.Series | None:
    w = close.dropna().resample("W-FRI").last().dropna()
    if len(w) < span + 5:
        return None
    return ema(w, span)


def bollinger_pctb(close: pd.Series, n: int = 20, k: float = 2.0) -> float | None:
    w = close.iloc[-n:]
    if len(w) < n:
        return None
    m, sd = float(w.mean()), float(w.std(ddof=0))
    if sd == 0:
        return None
    lo, hi = m - k * sd, m + k * sd
    return float((w.iloc[-1] - lo) / (hi - lo))


def month_points(close: pd.Series, months: int = 12) -> list[float | None]:
    """Closes at calendar-month offsets 0..months back from the last bar (on or before that date)."""
    close = close.dropna()
    idx = close.index
    last_dt = idx[-1]
    out = []
    for k in range(months + 1):
        dt = last_dt - pd.DateOffset(months=k)
        pos = idx.searchsorted(dt, side="right") - 1
        out.append(float(close.iloc[pos]) if pos >= 0 and idx[0] <= dt else None)
    return out


def positive_months(close: pd.Series, months: int = 12) -> tuple[int, int]:
    pts = month_points(close, months)
    moves = [pts[k - 1] / pts[k] - 1 for k in range(1, months + 1) if pts[k] and pts[k - 1]]
    return sum(1 for m in moves if m > 0), len(moves)


def gap_events(df: pd.DataFrame, days: int = 21, thr: float = 0.08) -> list[dict]:
    c, v = df["Close"].astype(float), df["Volume"].astype(float)
    ret = c.pct_change()
    out = []
    for dt in ret.iloc[-days:].index:
        r = ret.loc[dt]
        if pd.notna(r) and abs(r) >= thr:
            pos = c.index.get_loc(dt)
            base = v.iloc[max(0, pos - 20):pos].mean()
            volx = float(v.iloc[pos] / base) if base and base > 0 else None
            out.append({"date": str(dt.date()), "ret_pct": round(float(r) * 100, 1), "vol_x": round(volx, 1) if volx else None,
                        "sessions_ago": int(len(c) - 1 - pos)})
    return out


def volume_stats(df: pd.DataFrame) -> dict:
    v, c = df["Volume"].astype(float), df["Close"].astype(float)
    if len(df) < 25 or not v.iloc[-21:].sum():
        return {}
    base = float(v.iloc[-21:-1].mean())
    last20 = pd.DataFrame({"v": v.iloc[-20:], "chg": c.pct_change().iloc[-20:]})
    up, dn = float(last20[last20.chg > 0].v.sum()), float(last20[last20.chg < 0].v.sum())
    return {"vol_x": round(float(v.iloc[-1]) / base, 2) if base else None, "ud_ratio": round(up / dn, 2) if dn else None}


def _r(x, d=2):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(float(x), d)


def snapshot(df: pd.DataFrame) -> dict:
    """Everything the tables show as technical information for one stock (daily frame, newest last)."""
    c = df["Close"].astype(float)
    price = float(c.iloc[-1])
    out: dict = {"price": _r(price)}
    h, l, _, approx = _hlc(df)
    st = supertrend(df)
    if st["dir"].iloc[-1] != 0 and len(c) > 30:
        d = st["dir"].to_numpy()
        run = 1
        while run < len(d) and d[-1 - run] == d[-1]:
            run += 1
        out["supertrend"] = {"dir": "green" if d[-1] == 1 else "red", "line": _r(st["line"].iloc[-1]),
                             "days_in_trend": int(run if run < len(d) else run), "dist_pct": _r((price / st["line"].iloc[-1] - 1) * 100, 1),
                             "approx": approx}
    r = rsi_wilder(c)
    if pd.notna(r.iloc[-1]):
        v = float(r.iloc[-1])
        out["rsi"] = {"value": _r(v, 1), "zone": "overbought" if v >= 70 else "oversold" if v <= 30 else "neutral"}
    m = macd_hist(c)
    if len(c) > 40:
        hh, hp = float(m["hist"].iloc[-1]), float(m["hist"].iloc[-2])
        out["macd"] = {"hist": _r(hh, 3), "color": "green" if hh > 0 else "red", "rising": hh > hp,
                       "state": ("green, strengthening" if hh > 0 and hh > hp else "green, fading" if hh > 0 else
                                 "red, recovering" if hh > hp else "red, weakening")}
    we = weekly_ema(c, 50)
    if we is not None:
        ev = float(we.iloc[-1])
        out["ema_w50"] = {"value": _r(ev), "gap_pct": _r((price / ev - 1) * 100, 1), "gap_abs": _r(price - ev), "above": price > ev}
    a = atr_wilder(df, 14)
    if pd.notna(a.iloc[-1]):
        out["atr"] = {"value": _r(float(a.iloc[-1])), "pct": _r(float(a.iloc[-1]) / price * 100, 1), "approx": approx}
    hi52 = float(h.iloc[-252:].max())
    out["high52"] = {"value": _r(hi52), "below_pct": _r((price / hi52 - 1) * 100, 1)}
    out["pctb"] = _r(bollinger_pctb(c), 2)
    out["volume"] = volume_stats(df)
    out["gaps"] = gap_events(df)
    return out
