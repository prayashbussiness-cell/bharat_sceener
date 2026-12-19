"""Momentum_vs_MeanReversion_Filter (Nifty 250).

Runs two SEPARATE strategies on the same price download and returns two tables:
  * Momentum (12-1 rule)  -> top 25 stocks
  * Mean Reversion        -> top 20 stocks
Each row carries the current price and 1M..6M, 1Y, 2Y, 3Y returns (plus the month-by-month moves).
The strategies share only the price data and the liquidity rule - no shared scoring or ranking.

Momentum   : R(12-1) = close[-22] / close[-253] - 1, rank across the universe, top bucket = top 10%.
Mean rev.  : oversold snap-back: 1M return in bottom 10%, z-score(20d) <= -2, RSI(14) <= 30, with a
             news-gap guard and a liquidity guard.  Table = best 20 by score (full-signal stocks first).
All thresholds are env-tunable; see Cfg.  Deterministic, no LLM.
"""
from __future__ import annotations

import json
import math
import os
import pickle
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from backend.engine_core import load_universe
from backend.prices import download_history

DATA_DIR = os.environ.get("MVMR_DATA_DIR", "data")
STATE = "mvmr_momentum_state.json"
PRICE_CACHE = "mvmr_prices_cache.pkl"
BQFV_RESULT = "last_result_bqfv.json"
HORIZONS = [("1M", 1), ("2M", 2), ("3M", 3), ("4M", 4), ("5M", 5), ("6M", 6), ("1Y", 12), ("2Y", 24), ("3Y", 36)]
INDEXES = ["^NSEI", "^CRSLDX"]


def _e(name, default, cast=float):
    try:
        return cast(os.environ.get(name, default))
    except Exception:
        return cast(default)


@dataclass
class Cfg:
    mom_top_n: int = field(default_factory=lambda: _e("MVMR_MOM_TOP_N", 25, int))
    mom_bucket_pct: float = field(default_factory=lambda: _e("MVMR_MOM_BUCKET_PCT", 10))
    lookback: int = 252
    skip: int = 21
    mr_top_n: int = field(default_factory=lambda: _e("MVMR_MR_TOP_N", 20, int))
    mr_bucket_pct: float = field(default_factory=lambda: _e("MVMR_MR_BUCKET_PCT", 10))
    mr_rsi_max: float = field(default_factory=lambda: _e("MVMR_MR_RSI_MAX", 30))
    mr_z_max: float = field(default_factory=lambda: _e("MVMR_MR_Z_MAX", -2.0))
    min_turnover_cr: float = field(default_factory=lambda: _e("MVMR_MIN_TURNOVER_CR", 5.0))
    gap_drop: float = field(default_factory=lambda: _e("MVMR_GAP_DROP", -0.08))
    gap_vol_mult: float = field(default_factory=lambda: _e("MVMR_GAP_VOL_MULT", 3.0))
    stop_pct: float = field(default_factory=lambda: _e("MVMR_STOP_PCT", 0.08))
    time_stop_days: int = field(default_factory=lambda: _e("MVMR_TIME_STOP_DAYS", 10, int))
    target_vol: float = field(default_factory=lambda: _e("MVMR_TARGET_VOL", 0.12))
    cache_hours: float = field(default_factory=lambda: _e("MVMR_CACHE_HOURS", 6))
    period: str = field(default_factory=lambda: os.environ.get("MVMR_PERIOD", "4y"))
    quality_gate: bool = False


# --------------------------------------------------------------------------------------------
# Indicators
# --------------------------------------------------------------------------------------------
def rsi_wilder(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up, dn = d.clip(lower=0), -d.clip(upper=0)
    au = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = au / ad.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    out[(ad == 0) & (au > 0)] = 100.0
    return out


def zscore20(close: pd.Series) -> float | None:
    w = close.iloc[-20:]
    if len(w) < 20:
        return None
    sd = float(w.std(ddof=0))
    return None if sd == 0 else float((w.iloc[-1] - w.mean()) / sd)


def max_drawdown(close: pd.Series) -> float:
    return float((close / close.cummax() - 1).min() * 100)


def ann_vol(close: pd.Series) -> float | None:
    r = close.pct_change().dropna()
    return float(r.std() * math.sqrt(252) * 100) if len(r) > 20 else None


def horizon_returns(close: pd.Series) -> dict:
    """Cumulative 1M..6M,1Y,2Y,3Y returns and the month-by-month moves (calendar-month offsets)."""
    close = close.dropna()
    idx = close.index
    last_dt, last = idx[-1], float(close.iloc[-1])

    def at(months: int):
        dt = last_dt - pd.DateOffset(months=months)
        pos = idx.searchsorted(dt, side="right") - 1
        return float(close.iloc[pos]) if pos >= 0 and idx[0] <= dt else None

    pts = {m: at(m) for m in range(0, 37)}
    cum = {k: ((last / pts[m] - 1) * 100 if pts[m] else None) for k, m in HORIZONS}
    mon = {f"M-{k}": ((pts[k - 1] / pts[k] - 1) * 100 if pts[k] and pts[k - 1] else None) for k in range(6, 0, -1)}
    return {"cum": cum, "monthly": mon}


def _r(x, d=2):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(float(x), d)


# --------------------------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------------------------
def _cache_path(name): return os.path.join(DATA_DIR, name)


def load_prices(syms: list[str], cfg: Cfg, log=print, downloader=download_history) -> dict[str, pd.DataFrame]:
    tick = [s + ".NS" for s in syms]
    p = _cache_path(PRICE_CACHE)
    try:
        with open(p, "rb") as f:
            c = pickle.load(f)
        if time.time() - c["ts"] < cfg.cache_hours * 3600 and c["period"] == cfg.period and set(tick) <= set(c["data"]):
            log(f"Using cached prices ({len(c['data'])} symbols)")
            return {t: c["data"][t] for t in tick}
    except Exception:
        pass
    log(f"Downloading {cfg.period} of daily prices for {len(tick)} stocks")
    data = downloader(tick, period=cfg.period, log=log)
    if data:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(p, "wb") as f:
            pickle.dump({"ts": time.time(), "period": cfg.period, "data": data}, f)
    return data


def _state_load():
    try:
        with open(_cache_path(STATE)) as f:
            return json.load(f)
    except Exception:
        return {}


def _quality_lookup() -> dict:
    try:
        with open(_cache_path(BQFV_RESULT)) as f:
            return json.load(f).get("lookup") or {}
    except Exception:
        return {}


# --------------------------------------------------------------------------------------------
# Strategy 1: Momentum (12-1)
# --------------------------------------------------------------------------------------------
def build_momentum(stocks: dict[str, dict], cfg: Cfg) -> dict:
    """stocks[sym] = {'close': Series, 'turnover_cr': float|None, ...meta}.  Returns rows + book-keeping."""
    need = cfg.lookback + 1
    elig, ineligible = [], {"history": 0, "liquidity": 0}
    for s, d in stocks.items():
        c = d["close"]
        if len(c) < need:
            ineligible["history"] += 1
            continue
        if d["turnover_cr"] is None or d["turnover_cr"] < cfg.min_turnover_cr:
            ineligible["liquidity"] += 1
            continue
        sig = float(c.iloc[-1 - cfg.skip] / c.iloc[-need] - 1) * 100
        elig.append((s, sig))
    if not elig:
        return {"rows": [], "eligible": 0, "bucket_n": 0, "ineligible": ineligible}
    df = pd.DataFrame(elig, columns=["symbol", "sig"]).sort_values("sig", ascending=False).reset_index(drop=True)
    df["pctl"] = df["sig"].rank(pct=True) * 100
    bucket_n = max(10, round(len(df) * cfg.mom_bucket_pct / 100)) if len(df) >= 10 else len(df)
    rows = []
    for i, r in df.head(cfg.mom_top_n).iterrows():
        d = stocks[r.symbol]
        c12 = d["close"].iloc[-need:]
        rows.append({"rank": i + 1, "symbol": r.symbol, "signal_12_1": _r(r.sig), "percentile": _r(r.pctl, 1),
                     "in_top_bucket": bool(i < bucket_n), "vol_12m": _r(ann_vol(c12), 1), "max_dd_12m": _r(max_drawdown(c12), 1),
                     "turnover_cr": _r(d["turnover_cr"], 1)})
    return {"rows": rows, "eligible": len(df), "bucket_n": int(bucket_n), "ineligible": ineligible,
            "all_ranked": df["symbol"].tolist()}


def momentum_status(rows: list[dict], as_of: str, state: dict) -> tuple[dict, list[str], bool]:
    """NEW/HOLD vs last month's saved list; returns (new_state, exited_symbols, first_run)."""
    month = as_of[:7]
    cur = [r["symbol"] for r in rows]
    if state.get("month") == month:
        prev = state.get("prev_list")
        new_state = {**state, "list": cur}
    else:
        prev = state.get("list")
        new_state = {"month": month, "list": cur, "prev_list": prev}
    first = prev is None
    for r in rows:
        r["status"] = "—" if first else ("HOLD" if r["symbol"] in prev else "NEW")
    exited = [] if first else [s for s in prev if s not in cur]
    return new_state, exited, first


# --------------------------------------------------------------------------------------------
# Strategy 2: Mean reversion
# --------------------------------------------------------------------------------------------
def build_meanrev(stocks: dict[str, dict], cfg: Cfg, last_date: pd.Timestamp, quality: dict | None = None) -> dict:
    cand, ineligible = [], {"history": 0, "liquidity": 0}
    for s, d in stocks.items():
        c, v = d["close"], d["volume"]
        if len(c) < 60:
            ineligible["history"] += 1
            continue
        if d["turnover_cr"] is None or d["turnover_cr"] < cfg.min_turnover_cr:
            ineligible["liquidity"] += 1
            continue
        r1m = float(c.iloc[-1] / c.iloc[-22] - 1) * 100
        z = zscore20(c)
        rsi = float(rsi_wilder(c).iloc[-1])
        if z is None or math.isnan(rsi):
            ineligible["history"] += 1
            continue
        ret = c.pct_change()
        last21 = ret.iloc[-21:]
        wd_date = last21.idxmin()
        worst = float(last21.min())
        pos = c.index.get_loc(wd_date)
        base = v.iloc[max(0, pos - 20):pos].mean()
        volx = float(v.iloc[pos] / base) if base and base > 0 else None
        gap = bool(worst <= cfg.gap_drop and volx is not None and volx >= cfg.gap_vol_mult)
        cand.append(dict(symbol=s, r1m=r1m, z=z, rsi=rsi, sma20=float(c.iloc[-20:].mean()), price=float(c.iloc[-1]),
                         worst_day=worst * 100, worst_vol_x=volx, gap=gap, turnover_cr=d["turnover_cr"]))
    if not cand:
        return {"rows": [], "eligible": 0, "ineligible": ineligible, "excluded_gap": [], "full_signal": 0}
    df = pd.DataFrame(cand)
    df["pctl_low"] = df["r1m"].rank(pct=True) * 100                      # 0 = worst 1M loser
    df["s_loss"] = 100 - df["pctl_low"]
    df["s_z"] = (-df["z"] / 3).clip(0, 1) * 100
    df["s_rsi"] = ((50 - df["rsi"]) / 30).clip(0, 1) * 100
    df["score"] = 0.4 * df["s_loss"] + 0.3 * df["s_z"] + 0.3 * df["s_rsi"]
    df["sig_loss"] = df["pctl_low"] <= cfg.mr_bucket_pct
    df["sig_z"] = df["z"] <= cfg.mr_z_max
    df["sig_rsi"] = df["rsi"] <= cfg.mr_rsi_max
    df["met"] = df[["sig_loss", "sig_z", "sig_rsi"]].sum(axis=1)
    df["full"] = (df["met"] == 3) & (~df["gap"])
    excluded_gap = df[df["gap"]]["symbol"].tolist()
    ok = df[~df["gap"]].copy()
    q = quality or {}
    def qlabel(s):
        x = q.get(s)
        if not x:
            return None
        return "Pass T1+T2" if x.get("in_t2") else "Pass T1 only" if x.get("in_t1") else "Fails T1"
    ok["quality"] = ok["symbol"].map(qlabel)
    if cfg.quality_gate:
        ok = ok[ok["quality"] == "Pass T1+T2"]
    ok = ok.sort_values(["full", "met", "score"], ascending=[False, False, False]).reset_index(drop=True)
    tstop = (last_date + pd.offsets.BDay(cfg.time_stop_days)).strftime("%Y-%m-%d")
    rows = []
    for i, r in ok.head(cfg.mr_top_n).iterrows():
        rows.append({"rank": i + 1, "symbol": r.symbol, "score": _r(r.score, 1), "rsi14": _r(r.rsi, 1), "z20": _r(r.z, 2),
                     "ret_1m_pctl": _r(r.pctl_low, 1), "signals_met": int(r.met), "full_signal": bool(r.full),
                     "sig_loss": bool(r.sig_loss), "sig_z": bool(r.sig_z), "sig_rsi": bool(r.sig_rsi),
                     "target_price": _r(r.sma20), "upside_to_target": _r((r.sma20 / r.price - 1) * 100, 1),
                     "stop_price": _r(r.price * (1 - cfg.stop_pct)), "time_stop": tstop,
                     "worst_day_21d": _r(r.worst_day, 1), "worst_day_vol_x": _r(r.worst_vol_x, 1),
                     "turnover_cr": _r(r.turnover_cr, 1), "quality_gate": r.quality})
    return {"rows": rows, "eligible": int(len(df)), "ineligible": ineligible, "excluded_gap": excluded_gap,
            "full_signal": int(ok["full"].sum())}


# --------------------------------------------------------------------------------------------
# Market regime (crash-risk banner for momentum)
# --------------------------------------------------------------------------------------------
def regime(idx_close: pd.Series | None, mom_book_vol: float | None, cfg: Cfg) -> dict:
    if idx_close is None or len(idx_close) < 220:
        return {"state": "UNKNOWN", "note": "Index data unavailable, regime not assessed"}
    c = idx_close.dropna()
    last = float(c.iloc[-1])
    ma200 = float(c.iloc[-200:].mean())
    rv = c.pct_change().rolling(126).std() * math.sqrt(252)
    cur = float(rv.iloc[-1])
    med = float(rv.iloc[-756:].median())
    dd12 = float(last / c.iloc[-252:].max() - 1) * 100
    r20 = float(last / c.iloc[-21] - 1) * 100
    above, hi_vol = last > ma200, cur > med
    if dd12 <= -15 and hi_vol and r20 >= 8:
        state, act = "RED", "Bear-market rebound window (the 2009-style crash setup): cut momentum weight sharply."
    elif (not above) or hi_vol:
        state, act = "AMBER", "Market below its 200-day average or volatility above its norm: reduce size, expect bigger drawdowns."
    else:
        state, act = "GREEN", "Calm uptrend: normal weight."
    scalar = min(1.0, cfg.target_vol / (mom_book_vol / 100)) if mom_book_vol else None
    return {"state": state, "action": act, "index_above_200dma": above, "vol_6m_pct": _r(cur * 100, 1),
            "vol_3y_median_pct": _r(med * 100, 1), "drawdown_12m_pct": _r(dd12, 1), "index_20d_return_pct": _r(r20, 1),
            "momentum_book_vol_pct": _r(mom_book_vol, 1), "suggested_exposure": _r(scalar, 2),
            "target_vol_pct": cfg.target_vol * 100}


# --------------------------------------------------------------------------------------------
def run_filter(universe: str = "nifty250", log=print, cfg: Cfg | None = None, downloader=download_history,
               index_downloader=None, persist_state: bool = True) -> dict:
    cfg = cfg or Cfg()
    log("Loading universe")
    uni = load_universe(universe)
    syms = uni["symbol"].tolist()
    meta = {r.symbol: {"name": r.name, "sector": r.nse_sector} for r in uni.itertuples()}
    log(f"{len(syms)} symbols in universe")
    px = load_prices(syms, cfg, log=log, downloader=downloader)
    if len(px) < 0.5 * len(syms):
        raise RuntimeError(f"Yahoo returned prices for only {len(px)} of {len(syms)} stocks (cloud IPs are often throttled). "
                           "Try again in a few minutes or run locally.")
    log("Computing returns and indicators")
    stocks, skipped = {}, []
    for s in syms:
        d = px.get(s + ".NS")
        if d is None or len(d) < 30:
            skipped.append(s)
            continue
        c, v = d["Close"].astype(float), d["Volume"].astype(float)
        tv = (c * v).iloc[-63:].mean() / 1e7
        stocks[s] = {"close": c, "volume": v, "turnover_cr": None if math.isnan(tv) or tv <= 0 else float(tv)}
    last_date = max(d["close"].index[-1] for d in stocks.values())
    as_of = str(last_date.date())

    log("Strategy 1: Momentum 12-1")
    mom = build_momentum(stocks, cfg)
    state = _state_load()
    new_state, exited, first = momentum_status(mom["rows"], as_of, state)
    log("Strategy 2: Mean reversion")
    mr = build_meanrev(stocks, cfg, last_date, quality=_quality_lookup())

    def decorate(rows):
        for r in rows:
            s = r["symbol"]
            c = stocks[s]["close"]
            hr = horizon_returns(c)
            r.update(name=meta[s]["name"], sector=meta[s]["sector"], price=_r(c.iloc[-1]), last_date=str(c.index[-1].date()),
                     returns={k: _r(v, 1) for k, v in hr["cum"].items()}, monthly={k: _r(v, 1) for k, v in hr["monthly"].items()})
    decorate(mom["rows"])
    decorate(mr["rows"])

    log("Assessing market regime")
    idx_close = None
    idx_name = None
    getter = index_downloader or (lambda t: download_history([t], period=cfg.period))
    for t in INDEXES:
        d = getter(t).get(t)
        if d is not None and len(d) > 220:
            idx_close, idx_name = d["Close"].astype(float), t
            break
    book_vol = None
    if mom["rows"]:
        rets = pd.concat([stocks[r["symbol"]]["close"].pct_change().iloc[-126:] for r in mom["rows"]], axis=1).mean(axis=1).dropna()
        book_vol = float(rets.std() * math.sqrt(252) * 100) if len(rets) > 20 else None
    reg = regime(idx_close, book_vol, cfg)
    reg["index_used"] = idx_name

    if persist_state:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(_cache_path(STATE), "w") as f:
            json.dump(new_state, f)
    return {
        "generated_at": pd.Timestamp.now("UTC").isoformat(), "data_as_of": as_of, "universe": universe,
        "universe_size": len(syms), "with_prices": len(stocks), "skipped_no_data": skipped,
        "regime": reg,
        "momentum": {**{k: v for k, v in mom.items() if k != "all_ranked"}, "exited": exited, "first_run": first},
        "meanrev": mr,
        "config": {"mom_top_n": cfg.mom_top_n, "mom_bucket_pct": cfg.mom_bucket_pct, "mr_top_n": cfg.mr_top_n,
                   "mr_rsi_max": cfg.mr_rsi_max, "mr_z_max": cfg.mr_z_max, "mr_bucket_pct": cfg.mr_bucket_pct,
                   "min_turnover_cr": cfg.min_turnover_cr, "gap_drop_pct": cfg.gap_drop * 100, "gap_vol_mult": cfg.gap_vol_mult,
                   "stop_pct": cfg.stop_pct * 100, "time_stop_days": cfg.time_stop_days, "target_vol_pct": cfg.target_vol * 100,
                   "quality_gate": cfg.quality_gate},
    }
