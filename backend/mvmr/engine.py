"""Momentum_vs_MeanReversion_Filter (Nifty 250).

Runs two SEPARATE strategies on one price download and returns two tables:
  * Momentum (12-1 rule)  -> top 25 stocks            * Mean Reversion -> best 20 stocks
Each row carries the current price, 1M..6M/1Y/2Y/3Y returns and *information columns* that are never criteria:
daily Supertrend / RSI / MACD histogram, weekly 50 EMA gap, momentum quality (positive months, return per
volatility, 52-week-high distance, relative strength, sector rank), risk flags (results date, negative news, gap
days), volume / delivery confirmation and ATR-based trade-planner inputs.
The two strategies share only the price data, the liquidity rule and the informational columns - no shared score.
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

from backend import alerts, store, technicals as T
from backend.engine_core import load_universe
from backend.mvmr import extras as X
from backend.prices import download_history
from backend.technicals import rsi_wilder      # re-exported (tests and callers use E.rsi_wilder)

DATA_DIR = os.environ.get("MVMR_DATA_DIR", "data")
PRICE_CACHE = "mvmr_prices_cache.pkl"
PRICE_CACHE_V = 2                                # v2: frames also carry High/Low
BQFV_RESULT = "last_result_bqfv.json"
STATE_KEY, ALERT_KEY = "mvmr_momentum_state", "mvmr_alert_state"
HORIZONS = [("1M", 1), ("2M", 2), ("3M", 3), ("4M", 4), ("5M", 5), ("6M", 6), ("1Y", 12), ("2Y", 24), ("3Y", 36)]
INDEXES = ["^NSEI", "^CRSLDX"]
VIX = "^INDIAVIX"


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
    sector_cap: int = field(default_factory=lambda: _e("MVMR_SECTOR_CAP", 0, int))       # 0 = no cap
    breadth_min: float = field(default_factory=lambda: _e("MVMR_BREADTH_MIN", 40))       # % of stocks above 200-DMA
    vix_hi: float = field(default_factory=lambda: _e("MVMR_VIX_HI", 20))
    atr_mult: float = field(default_factory=lambda: _e("MVMR_ATR_MULT", 2.0))
    run_extras: bool = field(default_factory=lambda: _e("MVMR_EXTRAS", 1, int) == 1)   # delivery %, results dates, news
    quality_gate: bool = False        # only stocks that passed Business Quality + Financial Health (both tables)
    confirm_only: bool = False        # mean reversion: only stocks with a reversal confirmation


# --------------------------------------------------------------------------------------------
# Indicators / helpers
# --------------------------------------------------------------------------------------------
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
        if (c.get("v") == PRICE_CACHE_V and time.time() - c["ts"] < cfg.cache_hours * 3600 and c["period"] == cfg.period
                and set(tick) <= set(c["data"])):
            log(f"Using cached prices ({len(c['data'])} symbols)")
            return {t: c["data"][t] for t in tick}
    except Exception:
        pass
    log(f"Downloading {cfg.period} of daily prices for {len(tick)} stocks")
    data = downloader(tick, period=cfg.period, log=log)
    if data:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(p, "wb") as f:
            pickle.dump({"v": PRICE_CACHE_V, "ts": time.time(), "period": cfg.period, "data": data}, f)
    return data


def _quality_lookup() -> dict:
    try:
        with open(_cache_path(BQFV_RESULT)) as f:
            return json.load(f).get("lookup") or {}
    except Exception:
        return {}


def _qlabel(q: dict, s: str):
    x = (q or {}).get(s)
    if not x:
        return None
    return "Pass T1+T2" if x.get("in_t2") else "Pass T1 only" if x.get("in_t1") else "Fails T1"


# --------------------------------------------------------------------------------------------
# Strategy 1: Momentum (12-1)
# --------------------------------------------------------------------------------------------
def build_momentum(stocks: dict[str, dict], cfg: Cfg, quality: dict | None = None) -> dict:
    """stocks[sym] = {'close': Series, 'turnover_cr': float|None, optional 'high', 'sector'}."""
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
        return {"rows": [], "eligible": 0, "bucket_n": 0, "ineligible": ineligible, "sector_counts": {}, "skipped_cap": [], "skipped_quality": 0}
    df = pd.DataFrame(elig, columns=["symbol", "sig"]).sort_values("sig", ascending=False).reset_index(drop=True)
    df["pctl"] = df["sig"].rank(pct=True) * 100
    bucket_n = max(10, round(len(df) * cfg.mom_bucket_pct / 100)) if len(df) >= 10 else len(df)
    rows, counts, skipped_cap, skipped_q = [], {}, [], 0
    for i, r in df.iterrows():
        if len(rows) >= cfg.mom_top_n:
            break
        d = stocks[r.symbol]
        sec = d.get("sector") or "—"
        q = _qlabel(quality, r.symbol)
        if cfg.quality_gate and q != "Pass T1+T2":
            skipped_q += 1
            continue
        if cfg.sector_cap and counts.get(sec, 0) >= cfg.sector_cap:
            skipped_cap.append(r.symbol)
            continue
        counts[sec] = counts.get(sec, 0) + 1
        c12 = d["close"].iloc[-need:]
        pos, tot = T.positive_months(d["close"], 12)
        vol = ann_vol(c12)
        hi = d.get("high")
        hi52 = float((hi if hi is not None else d["close"]).iloc[-252:].max())
        rows.append({"rank": i + 1, "symbol": r.symbol, "signal_12_1": _r(r.sig), "percentile": _r(r.pctl, 1),
                     "in_top_bucket": bool(i < bucket_n), "vol_12m": _r(vol, 1), "max_dd_12m": _r(max_drawdown(c12), 1),
                     "turnover_cr": _r(d["turnover_cr"], 1), "pos_months": pos, "months_n": tot,
                     "ret_per_vol": _r(r.sig / vol, 2) if vol else None,
                     "below_52w_high": _r((float(d["close"].iloc[-1]) / hi52 - 1) * 100, 1), "quality": q})
    return {"rows": rows, "eligible": len(df), "bucket_n": int(bucket_n), "ineligible": ineligible,
            "sector_counts": counts, "skipped_cap": skipped_cap, "skipped_quality": skipped_q}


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
        rs = rsi_wilder(c)
        rsi, rsi_prev = float(rs.iloc[-1]), float(rs.iloc[-2])
        if z is None or math.isnan(rsi) or math.isnan(rsi_prev):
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
        hi = d.get("high")
        prev_high = float((hi if hi is not None else c).iloc[-2])
        confirm = bool(float(c.iloc[-1]) > prev_high or (rsi > rsi_prev and rsi_prev <= cfg.mr_rsi_max + 5))
        cand.append(dict(symbol=s, r1m=r1m, z=z, rsi=rsi, sma20=float(c.iloc[-20:].mean()), price=float(c.iloc[-1]),
                         worst_day=worst * 100, worst_vol_x=volx, gap=gap, turnover_cr=d["turnover_cr"],
                         pctb=T.bollinger_pctb(c), confirm=confirm))
    if not cand:
        return {"rows": [], "eligible": 0, "ineligible": ineligible, "excluded_gap": [], "full_signal": 0, "skipped_unconfirmed": 0}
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
    ok["quality"] = ok["symbol"].map(lambda s: _qlabel(quality, s))
    if cfg.quality_gate:
        ok = ok[ok["quality"] == "Pass T1+T2"]
    skipped_unconf = 0
    if cfg.confirm_only:
        skipped_unconf = int((~ok["confirm"]).sum())
        ok = ok[ok["confirm"]]
    ok = ok.sort_values(["full", "met", "score"], ascending=[False, False, False]).reset_index(drop=True)
    tstop = (last_date + pd.offsets.BDay(cfg.time_stop_days)).strftime("%Y-%m-%d")
    rows = []
    for i, r in ok.head(cfg.mr_top_n).iterrows():
        stop = r.price * (1 - cfg.stop_pct)
        up = r.sma20 / r.price - 1
        rows.append({"rank": i + 1, "symbol": r.symbol, "score": _r(r.score, 1), "rsi14": _r(r.rsi, 1), "z20": _r(r.z, 2),
                     "pctb": _r(r.pctb, 2), "confirmed": bool(r.confirm),
                     "ret_1m_pctl": _r(r.pctl_low, 1), "signals_met": int(r.met), "full_signal": bool(r.full),
                     "sig_loss": bool(r.sig_loss), "sig_z": bool(r.sig_z), "sig_rsi": bool(r.sig_rsi),
                     "target_price": _r(r.sma20), "upside_to_target": _r(up * 100, 1),
                     "stop_price": _r(stop), "time_stop": tstop,
                     "rr_ratio": _r((r.sma20 - r.price) / (r.price - stop), 2) if r.sma20 > r.price else None,
                     "worst_day_21d": _r(r.worst_day, 1), "worst_day_vol_x": _r(r.worst_vol_x, 1),
                     "turnover_cr": _r(r.turnover_cr, 1), "quality_gate": r.quality, "quality": r.quality})
    return {"rows": rows, "eligible": int(len(df)), "ineligible": ineligible, "excluded_gap": excluded_gap,
            "full_signal": int(ok["full"].sum()), "skipped_unconfirmed": skipped_unconf}


# --------------------------------------------------------------------------------------------
# Market regime (crash-risk banner for momentum) + breadth
# --------------------------------------------------------------------------------------------
def compute_breadth(stocks: dict[str, dict]) -> dict:
    a200 = a50 = up1m = n200 = n50 = n1m = 0
    for d in stocks.values():
        c = d["close"]
        if len(c) >= 200:
            n200 += 1
            a200 += float(c.iloc[-1]) > float(c.iloc[-200:].mean())
        if len(c) >= 50:
            n50 += 1
            a50 += float(c.iloc[-1]) > float(c.iloc[-50:].mean())
        if len(c) >= 22:
            n1m += 1
            up1m += float(c.iloc[-1]) > float(c.iloc[-22])
    pct = lambda a, n: _r(a / n * 100, 1) if n else None
    return {"above_200_pct": pct(a200, n200), "above_50_pct": pct(a50, n50), "up_1m_pct": pct(up1m, n1m), "n": len(stocks)}


def regime(idx_close: pd.Series | None, mom_book_vol: float | None, cfg: Cfg, breadth: dict | None = None,
           vix: float | None = None) -> dict:
    if idx_close is None or len(idx_close) < 220:
        return {"state": "UNKNOWN", "note": "Index data unavailable, regime not assessed", "breadth": breadth, "vix": vix}
    c = idx_close.dropna()
    last = float(c.iloc[-1])
    ma200 = float(c.iloc[-200:].mean())
    rv = c.pct_change().rolling(126).std() * math.sqrt(252)
    cur = float(rv.iloc[-1])
    med = float(rv.iloc[-756:].median())
    dd12 = float(last / c.iloc[-252:].max() - 1) * 100
    r20 = float(last / c.iloc[-21] - 1) * 100
    above, hi_vol = last > ma200, cur > med
    reasons = []
    if dd12 <= -15 and hi_vol and r20 >= 8:
        state, act = "RED", "Bear-market rebound window (the 2009-style crash setup): cut momentum weight sharply."
    elif (not above) or hi_vol:
        state, act = "AMBER", "Market below its 200-day average or volatility above its norm: reduce size, expect bigger drawdowns."
        reasons.append("index below 200-day average" if not above else "volatility above its 3-year median")
    else:
        state, act = "GREEN", "Calm uptrend: normal weight."
    if state == "GREEN":
        if breadth and breadth.get("above_200_pct") is not None and breadth["above_200_pct"] < cfg.breadth_min:
            state, act = "AMBER", f"Index looks calm but only {breadth['above_200_pct']}% of stocks are above their 200-day average (narrow market): reduce size."
            reasons.append("weak breadth")
        elif vix is not None and vix > cfg.vix_hi:
            state, act = "AMBER", f"India VIX {vix:.1f} is above {cfg.vix_hi:.0f}: options market expects larger swings, reduce size."
            reasons.append("high India VIX")
    scalar = min(1.0, cfg.target_vol / (mom_book_vol / 100)) if mom_book_vol else None
    return {"state": state, "action": act, "reasons": reasons, "index_above_200dma": above, "vol_6m_pct": _r(cur * 100, 1),
            "vol_3y_median_pct": _r(med * 100, 1), "drawdown_12m_pct": _r(dd12, 1), "index_20d_return_pct": _r(r20, 1),
            "momentum_book_vol_pct": _r(mom_book_vol, 1), "suggested_exposure": _r(scalar, 2),
            "target_vol_pct": cfg.target_vol * 100, "breadth": breadth, "vix": _r(vix, 1), "vix_hi": cfg.vix_hi,
            "breadth_min": cfg.breadth_min}


# --------------------------------------------------------------------------------------------
# Decoration: returns, technicals, strength, risk flags, planner inputs
# --------------------------------------------------------------------------------------------
def risk_flags(tech: dict, ex: dict | None) -> list[dict]:
    fl = []
    ex = ex or {}
    d = ex.get("results_in_days")
    if d is not None and 0 <= d <= 7:
        fl.append({"kind": "results", "text": f"Results in {d}d" if d else "Results today", "sev": "high" if d <= 3 else "warn"})
    if (ex.get("neg_news") or 0) >= 1:
        fl.append({"kind": "news", "text": f"{ex['neg_news']} negative headline(s), 5d", "sev": "high" if ex["neg_news"] >= 2 else "warn"})
    for g in (tech.get("gaps") or []):
        if g["sessions_ago"] <= 10:
            fl.append({"kind": "gap", "text": f"{'Gap down' if g['ret_pct'] < 0 else 'Jump'} {g['ret_pct']:+.1f}%{' on ' + str(g['vol_x']) + 'x vol' if g.get('vol_x') else ''}, {g['sessions_ago']}d ago",
                       "sev": "high" if g["ret_pct"] < 0 else "warn"})
            break
    rsi = (tech.get("rsi") or {}).get("value")
    if rsi is not None and rsi >= 80:
        fl.append({"kind": "rsi", "text": f"RSI {rsi:.0f} overheated", "sev": "warn"})
    atr = (tech.get("atr") or {}).get("pct")
    if atr is not None and atr >= 5:
        fl.append({"kind": "vol", "text": f"Very volatile (ATR {atr:.1f}%)", "sev": "warn"})
    return fl


def decorate(rows: list[dict], stocks: dict, meta: dict, ctx: dict, cfg: Cfg) -> None:
    for r in rows:
        s = r["symbol"]
        d = stocks[s]
        c = d["close"]
        hr = ctx["hr"][s]
        frame = d.get("df")
        if frame is None:
            frame = pd.DataFrame({"Close": c, "Volume": d["volume"]})
        tech = T.snapshot(frame)
        price = float(c.iloc[-1])
        sec = meta[s]["sector"]
        sec_info = ctx["sector_rank"].get(sec)
        r6 = hr["cum"].get("6M")
        r.update(name=meta[s]["name"], sector=sec, price=_r(price), last_date=str(c.index[-1].date()),
                 day_change_pct=_r((price / float(c.iloc[-2]) - 1) * 100, 2) if len(c) > 1 else None,
                 returns={k: _r(v, 1) for k, v in hr["cum"].items()}, monthly={k: _r(v, 1) for k, v in hr["monthly"].items()},
                 tech=tech, sector_rank=sec_info["rank"] if sec_info else None, sector_count=len(ctx["sector_rank"]),
                 sector_6m_median=sec_info["median_6m"] if sec_info else None,
                 rs_6m_nifty=_r(r6 - ctx["idx_6m"], 1) if r6 is not None and ctx.get("idx_6m") is not None else None,
                 rs_6m_sector=_r(r6 - sec_info["median_6m"], 1) if r6 is not None and sec_info and sec_info["median_6m"] is not None else None,
                 volume=tech.get("volume") or {}, delivery=ctx["delivery"].get(s))
        ex = ctx["extras"].get(s)
        r["events"] = ex
        r["risk_flags"] = risk_flags(tech, ex)
        atr = (tech.get("atr") or {}).get("value")
        r["plan"] = {"atr": atr, "atr_pct": (tech.get("atr") or {}).get("pct"),
                     "atr_stop": _r(max(price - cfg.atr_mult * atr, 0)) if atr else None,
                     "risk_per_share_atr": _r(min(cfg.atr_mult * atr, price)) if atr else None}
        if "stop_price" in r and r["stop_price"]:
            r["plan"]["risk_per_share_stop"] = _r(price - r["stop_price"])


def sector_strength(stocks: dict, meta: dict, hr: dict) -> dict:
    by: dict[str, list[float]] = {}
    for s in stocks:
        v = hr[s]["cum"].get("6M")
        if v is not None:
            by.setdefault(meta[s]["sector"], []).append(v)
    med = {k: float(np.median(v)) for k, v in by.items() if len(v) >= 3}
    order = sorted(med, key=lambda k: -med[k])
    return {k: {"rank": i + 1, "median_6m": _r(med[k], 1), "n": len(by[k])} for i, k in enumerate(order)}


def data_health(stocks: dict, last_date: pd.Timestamp) -> dict:
    stale, jumps = [], []
    for s, d in stocks.items():
        c = d["close"]
        if (last_date - c.index[-1]).days >= 4:
            stale.append(s)
        r = c.pct_change().iloc[-10:].abs()
        if len(r) and float(r.max()) >= 0.40:
            jumps.append(s)
    return {"stale": stale[:15], "stale_n": len(stale), "suspicious_jumps": jumps[:15], "suspicious_n": len(jumps)}


# --------------------------------------------------------------------------------------------
def run_filter(universe: str = "nifty250", log=print, cfg: Cfg | None = None, downloader=download_history,
               index_downloader=None, persist_state: bool = True, delivery_getter=None, extras_fns=None) -> dict:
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
        stocks[s] = {"close": c, "volume": v, "df": d, "high": d["High"].astype(float) if "High" in d.columns else None,
                     "sector": meta[s]["sector"], "turnover_cr": None if math.isnan(tv) or tv <= 0 else float(tv)}
    last_date = max(d["close"].index[-1] for d in stocks.values())
    as_of = str(last_date.date())
    hr = {s: horizon_returns(d["close"]) for s, d in stocks.items()}
    quality = _quality_lookup()

    log("Strategy 1: Momentum 12-1")
    mom = build_momentum(stocks, cfg, quality)
    state = store.kv_get(STATE_KEY, {}) or {}
    new_state, exited, first = momentum_status(mom["rows"], as_of, state)
    log("Strategy 2: Mean reversion")
    mr = build_meanrev(stocks, cfg, last_date, quality=quality)

    log("Assessing market regime")
    getter = index_downloader or (lambda t: download_history([t], period=cfg.period))
    idx_close = idx_name = None
    for t in INDEXES:
        d = getter(t).get(t)
        if d is not None and len(d) > 220:
            idx_close, idx_name = d["Close"].astype(float), t
            break
    vix = None
    try:
        dv = getter(VIX).get(VIX)
        if dv is not None and len(dv):
            vix = float(dv["Close"].iloc[-1])
    except Exception:
        pass
    book_vol = None
    if mom["rows"]:
        rets = pd.concat([stocks[r["symbol"]]["close"].pct_change().iloc[-126:] for r in mom["rows"]], axis=1).mean(axis=1).dropna()
        book_vol = float(rets.std() * math.sqrt(252) * 100) if len(rets) > 20 else None
    breadth = compute_breadth(stocks)
    reg = regime(idx_close, book_vol, cfg, breadth=breadth, vix=vix)
    reg["index_used"] = idx_name

    log("Adding technical and risk columns")
    ctx = {"hr": hr, "sector_rank": sector_strength(stocks, meta, hr), "delivery": {}, "extras": {},
           "idx_6m": horizon_returns(idx_close)["cum"]["6M"] if idx_close is not None else None}
    shown = list(dict.fromkeys([r["symbol"] for r in mom["rows"]] + [r["symbol"] for r in mr["rows"]]))
    extras_status = {"delivery": False, "events_news": False}
    if cfg.run_extras:
        try:
            ctx["delivery"] = X.fetch_delivery(last_date.date(), getter=delivery_getter)
            extras_status["delivery"] = bool(ctx["delivery"])
        except Exception:
            pass
        try:
            kw = {"cal_fn": extras_fns[0], "news_fn": extras_fns[1]} if extras_fns else {}
            ctx["extras"] = X.fetch_row_extras(shown, today=last_date.date(), **kw)
            extras_status["events_news"] = any(v.get("results_in_days") is not None or v.get("news_n") is not None for v in ctx["extras"].values())
        except Exception:
            pass
    decorate(mom["rows"], stocks, meta, ctx, cfg)
    decorate(mr["rows"], stocks, meta, ctx, cfg)

    res = {
        "generated_at": pd.Timestamp.now("UTC").isoformat(), "data_as_of": as_of, "universe": universe,
        "universe_size": len(syms), "with_prices": len(stocks), "skipped_no_data": skipped,
        "regime": reg, "data_health": data_health(stocks, last_date), "extras_status": extras_status,
        "sectors": [{"sector": k, **v} for k, v in ctx["sector_rank"].items()],
        "momentum": {**mom, "exited": exited, "first_run": first},
        "meanrev": mr,
        "config": {"mom_top_n": cfg.mom_top_n, "mom_bucket_pct": cfg.mom_bucket_pct, "mr_top_n": cfg.mr_top_n,
                   "mr_rsi_max": cfg.mr_rsi_max, "mr_z_max": cfg.mr_z_max, "mr_bucket_pct": cfg.mr_bucket_pct,
                   "min_turnover_cr": cfg.min_turnover_cr, "gap_drop_pct": cfg.gap_drop * 100, "gap_vol_mult": cfg.gap_vol_mult,
                   "stop_pct": cfg.stop_pct * 100, "time_stop_days": cfg.time_stop_days, "target_vol_pct": cfg.target_vol * 100,
                   "quality_gate": cfg.quality_gate, "sector_cap": cfg.sector_cap, "confirm_only": cfg.confirm_only,
                   "atr_mult": cfg.atr_mult},
        "storage": store.backend_name(),
    }
    if persist_state:
        store.kv_set(STATE_KEY, new_state)
        run_date = as_of
        logrows = [{"run_date": run_date, "list_name": "momentum", "symbol": r["symbol"], "entry_price": r["price"], "rank": r["rank"],
                    "extra": {"signal": r["signal_12_1"]}} for r in mom["rows"]]
        for r in mr["rows"]:
            base = {"run_date": run_date, "symbol": r["symbol"], "entry_price": r["price"], "rank": r["rank"],
                    "extra": {"score": r["score"], "signals_met": r["signals_met"]}}
            logrows.append({**base, "list_name": "meanrev"})
            if r["full_signal"]:
                logrows.append({**base, "list_name": "meanrev_full"})
        try:
            store.append_signals(logrows)
        except Exception:
            pass
        msgs, st_new = alerts.build_alerts(store.kv_get(ALERT_KEY, None), res)
        store.kv_set(ALERT_KEY, st_new)
        sent = alerts.send("\n".join(msgs), subject="Momentum / Mean Reversion alert") if msgs and alerts.channels() else {}
        res["alerts"] = {"channels": alerts.channels(), "messages": msgs, "sent": sent}
    return res
