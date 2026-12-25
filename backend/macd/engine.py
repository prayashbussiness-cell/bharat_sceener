"""MACD(12,26,9) cross near the zero line, on closed candles only."""
from datetime import datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf

IST = ZoneInfo("Asia/Kolkata")
NIFTY500 = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
CLOSE = time(15, 30)
# Yahoo has no 3m candles, so they are built from 1m candles.
TIMEFRAMES = {
    "1wk": {"interval": "1wk", "period": "5y", "band": 2.0},
    "1d":  {"interval": "1d",  "period": "2y", "band": 1.0},
    "15m": {"interval": "15m", "period": "60d", "band": 0.3},
    "3m":  {"interval": "1m",  "period": "7d", "band": 0.15},
}
AGG = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}


def load_nifty500():
    r = requests.get(NIFTY500, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    r.raise_for_status()
    df = pd.read_csv(StringIO(r.text))
    return dict(zip(df["Symbol"].str.strip(), df["Company Name"].str.strip()))


def closed_bars(df, tf, now):
    """Turn raw Yahoo bars into completed candles of the chosen timeframe."""
    df = df.dropna(subset=["Close"])
    if df.empty:
        return df
    if tf in ("3m", "15m"):
        idx = df.index
        df.index = idx.tz_localize(IST) if idx.tz is None else idx.tz_convert(IST)
        if tf == "3m":
            df = df.resample("3min", origin="start_day", offset="9h15min").agg(AGG).dropna(subset=["Close"])
        length = timedelta(minutes=int(tf[:-1]))
        done = [t + length <= now for t in df.index]
    else:
        done = []
        for t in df.index:
            d = t.date()
            if tf == "1wk":
                d += timedelta(days=4 - d.weekday())  # that week's Friday
            done.append(datetime.combine(d, CLOSE, IST) <= now)
    return df[done]


def check(df, band, direction="up", lookback=1):
    """Return details if the newest qualifying cross passes every rule, else None."""
    if len(df) < 80:
        return None
    c = df["Close"]
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    ema40 = c.ewm(span=40, adjust=False).mean()
    vol_avg = df["Volume"].rolling(20).mean()
    s = 1 if direction == "up" else -1
    diff = (macd - sig) * s
    for ago in range(lookback):
        i = len(df) - 1 - ago
        if not (diff.iloc[i] > 0 and diff.iloc[i - 1] <= 0):
            continue
        dist = macd.iloc[i] / c.iloc[i] * 100
        ok = (abs(dist) <= band
              and (c.iloc[i] - ema40.iloc[i]) * s > 0
              and (direction == "down" or df["Volume"].iloc[i] > vol_avg.iloc[i])
              and diff.iloc[-1] > 0)  # cross has not reversed since
        if not ok:
            return None
        swing = df["Low" if s == 1 else "High"].iloc[max(0, i - 9): i + 1]
        return {
            "close": round(float(c.iloc[-1]), 2),
            "macd_pct": round(float(dist), 3),
            "vol_x": round(float(df["Volume"].iloc[i] / vol_avg.iloc[i]), 2) if vol_avg.iloc[i] else None,
            "trigger": round(float(df["High" if s == 1 else "Low"].iloc[i]), 2),
            "stop": round(float(swing.min() if s == 1 else swing.max()), 2),
            "candle": df.index[i].strftime("%d %b %Y" if band >= 1 else "%d %b %H:%M"),
            "bars_ago": ago,
        }
    return None


def scan(tf, band, direction, lookback, progress=lambda p: None):
    cfg = TIMEFRAMES[tf]
    names = load_nifty500()
    symbols = list(names)
    now = datetime.now(IST)
    hits, with_data, latest = [], 0, None
    for start in range(0, len(symbols), 50):
        batch = symbols[start:start + 50]
        data = yf.download([s + ".NS" for s in batch], period=cfg["period"], interval=cfg["interval"],
                           group_by="ticker", auto_adjust=True, progress=False, threads=True)
        for sym in batch:
            try:
                df = closed_bars(data[sym + ".NS"].copy(), tf, now)
            except KeyError:
                continue
            if df.empty:
                continue
            with_data += 1
            latest = max(latest or df.index[-1], df.index[-1])
            hit = check(df, band, direction, lookback)
            if hit:
                hits.append({"symbol": sym, "name": names[sym], **hit})
        progress(min(100, round((start + len(batch)) * 100 / len(symbols))))
    if not with_data:
        raise RuntimeError("Yahoo Finance returned no data (possibly rate limited). Try again later.")
    hits.sort(key=lambda h: (h["bars_ago"], abs(h["macd_pct"])))
    return {"timeframe": tf, "direction": direction, "band": band, "results": hits,
            "scanned": with_data, "total": len(symbols),
            "latest_candle": str(latest), "run_at": now.strftime("%d %b %Y %H:%M IST")}
