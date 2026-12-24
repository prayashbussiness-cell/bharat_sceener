import numpy as np
import pandas as pd
import pytest

from backend import technicals as T

N = 600
IDX = pd.bdate_range(end=pd.Timestamp("2026-12-18"), periods=N)


def frame(fn, noise=0.004, seed=1):
    rng = np.random.default_rng(seed)
    c = fn(np.arange(N)) * (1 + rng.normal(0, noise, N))
    return pd.DataFrame({"Close": c, "High": c * 1.006, "Low": c * 0.994, "Volume": np.full(N, 1e6)}, index=IDX)


def test_supertrend_follows_trend_and_flips():
    up = frame(lambda t: 100 + t * 0.3)
    assert T.supertrend(up)["dir"].iloc[-1] == 1 and T.snapshot(up)["supertrend"]["dir"] == "green"
    dn = frame(lambda t: 400 - t * 0.3)
    assert T.snapshot(dn)["supertrend"]["dir"] == "red"
    rev = frame(lambda t: np.where(t < N - 25, 100 + t * 0.3, 100 + (N - 25) * 0.3 - (t - (N - 25)) * 3.5), noise=0.002)
    s = T.snapshot(rev)["supertrend"]
    assert s["dir"] == "red" and s["days_in_trend"] <= 25
    line = T.supertrend(up)["line"].iloc[-1]
    assert line < up["Close"].iloc[-1]                                   # green line sits below price
    assert T.snapshot(dn)["supertrend"]["line"] > dn["Close"].iloc[-1]   # red line sits above price


def test_rsi_macd_states():
    up = frame(lambda t: 100 + t * 0.3)
    s = T.snapshot(up)
    assert s["rsi"]["value"] > 50 and s["macd"]["color"] in ("green", "red")
    fall = frame(lambda t: np.where(t < N - 30, 200, 200 - (t - (N - 30)) * 3), noise=0.001)
    sf = T.snapshot(fall)
    assert sf["rsi"]["zone"] == "oversold" and sf["macd"]["color"] == "red"
    assert ("weakening" in sf["macd"]["state"]) or ("recovering" in sf["macd"]["state"])


def test_weekly_ema50_gap_and_color():
    up = frame(lambda t: 100 + t * 0.3)
    e = T.snapshot(up)["ema_w50"]
    assert e["above"] and e["gap_pct"] > 0 and e["value"] < up["Close"].iloc[-1]
    dn = frame(lambda t: 400 - t * 0.3)
    e2 = T.snapshot(dn)["ema_w50"]
    assert not e2["above"] and e2["gap_pct"] < 0 and e2["gap_abs"] < 0
    assert T.weekly_ema(up["Close"].iloc[-120:], 50) is None            # < 55 weeks -> not enough history


def test_weekly_ema_matches_manual_ewm():
    c = frame(lambda t: 100 + t * 0.2)["Close"]
    w = c.resample("W-FRI").last().dropna()
    assert T.weekly_ema(c, 50).iloc[-1] == pytest.approx(w.ewm(span=50, adjust=False).mean().iloc[-1])


def test_positive_months_high52_pctb_gaps_volume():
    c = pd.DataFrame({"Close": np.linspace(100, 200, N), "Volume": np.full(N, 1e6)}, index=IDX)
    assert T.positive_months(c["Close"])[0] == 12
    s = T.snapshot(c)
    assert s["high52"]["below_pct"] == pytest.approx(0.0, abs=0.01) and s["atr"]["approx"] is True
    g = c.copy()
    g.iloc[-3:, 0] *= 0.88
    g.iloc[-3, 1] = 5e6
    ev = T.snapshot(g)["gaps"]
    assert ev and ev[0]["ret_pct"] <= -8 and ev[0]["vol_x"] >= 4
    assert T.snapshot(g)["volume"]["vol_x"] is not None
