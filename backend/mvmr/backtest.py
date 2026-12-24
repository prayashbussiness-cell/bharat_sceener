"""Backtests for the two strategies on the cached price download (same rules as the live filter).

HONEST LIMITS (also shown on the page): the universe is TODAY's Nifty 250 list (survivorship bias flatters results),
the window is only what the 4-year download covers (about 3 years of testable momentum months), entries are at the
close, costs are a flat assumption, no taxes, no price impact.  It measures the rules, it does not promise returns.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from backend.technicals import rsi_wilder


def _metrics(rets: pd.Series, periods_per_year: float) -> dict:
    rets = rets.dropna()
    if len(rets) < 3:
        return {}
    eq = (1 + rets).cumprod()
    yrs = len(rets) / periods_per_year
    sd = float(rets.std())
    return {"total_return_pct": round(float(eq.iloc[-1] - 1) * 100, 1),
            "cagr_pct": round(float(eq.iloc[-1] ** (1 / yrs) - 1) * 100, 1) if yrs > 0 else None,
            "vol_pct": round(sd * math.sqrt(periods_per_year) * 100, 1),
            "sharpe_rf0": round(float(rets.mean()) / sd * math.sqrt(periods_per_year), 2) if sd else None,
            "max_drawdown_pct": round(float((eq / eq.cummax() - 1).min()) * 100, 1), "periods": int(len(rets))}


def _frames(prices: dict[str, pd.DataFrame]):
    C = pd.concat({k.replace(".NS", ""): v["Close"] for k, v in prices.items()}, axis=1).sort_index()
    V = pd.concat({k.replace(".NS", ""): v["Volume"] for k, v in prices.items()}, axis=1).reindex(C.index)
    return C, V


def _curve(dates, *series) -> dict:
    out = {"dates": [str(d.date()) if hasattr(d, "date") else str(d) for d in dates]}
    for name, s in series:
        eq = (1 + s.fillna(0)).cumprod() * 100
        out[name] = [round(float(x), 2) for x in eq]
    return out


# ------------------------------------------------------------------ momentum (monthly)
def momentum_backtest(C: pd.DataFrame, V: pd.DataFrame, bench: pd.Series | None, top_n=25, skip=21, lookback=252,
                      cost_bps=30.0, min_turnover_cr=5.0) -> dict:
    turnover = (C * V).rolling(63).mean() / 1e7
    month_end = C.groupby([C.index.year, C.index.month]).tail(1).index
    pos = [C.index.get_loc(d) for d in month_end]
    pos = [p for p in pos if p >= lookback]
    if len(pos) < 4:
        return {"error": "Not enough history for a momentum backtest (needs 13+ months)."}
    rows, prev, dates = [], set(), []
    for a, b in zip(pos[:-1], pos[1:]):
        sig = C.iloc[a - skip] / C.iloc[a - lookback] - 1
        ok = sig.notna() & (turnover.iloc[a] >= min_turnover_cr) & C.iloc[a].notna() & C.iloc[b].notna()
        if ok.sum() < top_n:
            continue
        pick = sig[ok].sort_values(ascending=False).head(top_n).index
        period = C.iloc[b][pick] / C.iloc[a][pick] - 1
        ew = (C.iloc[b][ok] / C.iloc[a][ok] - 1).mean()
        changed = len(set(pick) - prev) if prev else top_n
        cost = (changed / top_n) * (cost_bps / 1e4) * (2 if prev else 1)
        rows.append((float(period.mean()) - cost, float(period.mean()), float(ew), changed / top_n))
        dates.append(C.index[b])
        prev = set(pick)
    if not rows:
        return {"error": "No eligible months."}
    df = pd.DataFrame(rows, columns=["net", "gross", "ew", "turnover"], index=dates)
    nifty = None
    if bench is not None:
        bm = bench.reindex(C.index).ffill()
        nifty = pd.Series([bm.iloc[p2] / bm.iloc[p1] - 1 for p1, p2 in zip(pos[:-1], pos[1:])][-len(df):], index=df.index)
    out = {"strategy_net": _metrics(df["net"], 12), "strategy_gross": _metrics(df["gross"], 12),
           "equal_weight_universe": _metrics(df["ew"], 12), "nifty50": _metrics(nifty, 12) if nifty is not None else None,
           "hit_rate_vs_universe_pct": round(float((df["net"] > df["ew"]).mean()) * 100, 1),
           "avg_monthly_turnover_pct": round(float(df["turnover"].mean()) * 100, 1),
           "best_month_pct": round(float(df["net"].max()) * 100, 1), "worst_month_pct": round(float(df["net"].min()) * 100, 1),
           "months": len(df), "from": str(df.index[0].date()), "to": str(df.index[-1].date()),
           "curve": _curve(df.index, ("strategy", df["net"]), ("universe_equal_weight", df["ew"]),
                           *([("nifty50", nifty)] if nifty is not None else []))}
    return out


# ------------------------------------------------------------------ mean reversion (daily)
def meanrev_matrices(C: pd.DataFrame, V: pd.DataFrame, min_turnover_cr=5.0, gap_drop=-0.08, gap_mult=3.0) -> dict:
    liquid = ((C * V).rolling(63).mean() / 1e7) >= min_turnover_cr
    r1m = (C / C.shift(21) - 1).where(liquid)
    pct = r1m.rank(axis=1, pct=True) * 100
    sma20 = C.rolling(20).mean()
    z = (C - sma20) / C.rolling(20).std(ddof=0)
    rsi = C.apply(rsi_wilder)
    ret = C.pct_change()
    gapday = (ret <= gap_drop) & (V >= gap_mult * V.rolling(20).mean().shift(1))
    gap21 = gapday.rolling(21).max().fillna(0).astype(bool)
    return {"C": C, "pct": pct, "z": z, "rsi": rsi, "sma20": sma20, "gap21": gap21, "liquid": liquid}


def meanrev_sim(M: dict, rsi_max=30.0, z_max=-2.0, bucket=10.0, stop=0.08, time_stop=10, max_pos=10, cost_bps=30.0) -> dict:
    C, pct, z, rsi, sma20 = M["C"], M["pct"], M["z"], M["rsi"], M["sma20"]
    sig = (pct <= bucket) & (z <= z_max) & (rsi <= rsi_max) & (~M["gap21"]) & M["liquid"]
    n, cols = len(C), list(C.columns)
    Cv, S, Z, SM, R = C.to_numpy(), sig.to_numpy(), z.to_numpy(), sma20.to_numpy(), rsi.to_numpy()
    w, cost = 1.0 / max_pos, cost_bps / 1e4
    open_pos, trades, port = {}, [], np.zeros(n)
    start = int(np.argmax(~np.isnan(R).all(axis=1))) + 70
    for d in range(max(start, 1), n):
        for j in list(open_pos):
            p = open_pos[j]
            r = Cv[d, j] / Cv[d - 1, j] - 1
            if np.isnan(r):
                r = 0.0
            port[d] += w * r
            held = d - p["i"]
            why = None
            if Cv[d, j] <= p["entry"] * (1 - stop):
                why = "stop"
            elif not np.isnan(SM[d, j]) and Cv[d, j] >= SM[d, j]:
                why = "target"
            elif not np.isnan(R[d, j]) and R[d, j] > 50:
                why = "rsi>50"
            elif held >= time_stop:
                why = "time"
            if why:
                port[d] -= w * cost
                trades.append({"symbol": cols[j], "entry_date": str(C.index[p["i"]].date()), "exit_date": str(C.index[d].date()),
                               "entry": round(float(p["entry"]), 2), "exit": round(float(Cv[d, j]), 2),
                               "ret_pct": round((Cv[d, j] / p["entry"] - 1) * 100 - 2 * cost * 100, 2), "days": int(held), "why": why})
                del open_pos[j]
        free = max_pos - len(open_pos)
        if free > 0:
            cand = [j for j in np.where(S[d - 1])[0] if j not in open_pos and not np.isnan(Cv[d, j])]
            cand.sort(key=lambda j: Z[d - 1, j])
            for j in cand[:free]:
                open_pos[j] = {"i": d, "entry": Cv[d, j]}
                port[d] -= w * cost
    ser = pd.Series(port, index=C.index).iloc[max(start, 1):]
    rets = pd.Series([t["ret_pct"] for t in trades], dtype=float)
    stats = {}
    if len(rets):
        wins, loss = rets[rets > 0], rets[rets <= 0]
        stats = {"trades": int(len(rets)), "win_rate_pct": round(float((rets > 0).mean()) * 100, 1), "avg_trade_pct": round(float(rets.mean()), 2),
                 "median_trade_pct": round(float(rets.median()), 2), "avg_win_pct": round(float(wins.mean()), 2) if len(wins) else None,
                 "avg_loss_pct": round(float(loss.mean()), 2) if len(loss) else None,
                 "profit_factor": round(float(wins.sum() / abs(loss.sum())), 2) if len(loss) and loss.sum() != 0 else None,
                 "avg_days_held": round(float(np.mean([t["days"] for t in trades])), 1),
                 "exits": {k: int(sum(1 for t in trades if t["why"] == k)) for k in ("target", "rsi>50", "stop", "time")}}
    return {"portfolio": _metrics(ser, 252), "trade_stats": stats, "series": ser, "trades": trades}


def meanrev_backtest(C: pd.DataFrame, V: pd.DataFrame, bench: pd.Series | None, cost_bps=30.0, min_turnover_cr=5.0,
                     rsi_max=30.0, z_max=-2.0, bucket=10.0, stop=0.08, time_stop=10, max_pos=10) -> dict:
    M = meanrev_matrices(C, V, min_turnover_cr)
    base = meanrev_sim(M, rsi_max, z_max, bucket, stop, time_stop, max_pos, cost_bps)
    ser = base["series"]
    if len(ser) < 60:
        return {"error": "Not enough history for a mean-reversion backtest."}
    ew = C.pct_change().mean(axis=1).reindex(ser.index)
    nf = bench.reindex(C.index).ffill().pct_change().reindex(ser.index) if bench is not None else None
    sens = []
    for rs in (25, 30, 35):
        for zz in (-1.5, -2.0, -2.5):
            r = meanrev_sim(M, rs, zz, bucket, stop, time_stop, max_pos, cost_bps)
            m, ts = r["portfolio"], r["trade_stats"]
            sens.append({"rsi_max": rs, "z_max": zz, "trades": ts.get("trades", 0), "win_rate_pct": ts.get("win_rate_pct"),
                         "avg_trade_pct": ts.get("avg_trade_pct"), "cagr_pct": m.get("cagr_pct"), "max_drawdown_pct": m.get("max_drawdown_pct")})
    return {"portfolio": base["portfolio"], "trade_stats": base["trade_stats"],
            "equal_weight_universe": _metrics(ew, 252), "nifty50": _metrics(nf, 252) if nf is not None else None,
            "from": str(ser.index[0].date()), "to": str(ser.index[-1].date()), "max_positions": max_pos,
            "curve": _curve(ser.index, ("strategy", ser), ("universe_equal_weight", ew), *([("nifty50", nf)] if nf is not None else [])),
            "recent_trades": base["trades"][-15:][::-1], "sensitivity": sens}


def momentum_sensitivity(C, V, bench, cost_bps=30.0, min_turnover_cr=5.0) -> list[dict]:
    out = []
    for top_n, skip in ((15, 21), (25, 21), (40, 21), (25, 0)):
        r = momentum_backtest(C, V, bench, top_n=top_n, skip=skip, cost_bps=cost_bps, min_turnover_cr=min_turnover_cr)
        m = r.get("strategy_net") or {}
        out.append({"top_n": top_n, "skip_last_month": skip > 0, "cagr_pct": m.get("cagr_pct"), "max_drawdown_pct": m.get("max_drawdown_pct"),
                    "sharpe_rf0": m.get("sharpe_rf0"), "avg_turnover_pct": r.get("avg_monthly_turnover_pct")})
    return out


def run_backtests(prices: dict[str, pd.DataFrame], bench_df: pd.DataFrame | None, cost_bps=30.0, min_turnover_cr=5.0) -> dict:
    C, V = _frames(prices)
    bench = bench_df["Close"].astype(float) if bench_df is not None else None
    mom = momentum_backtest(C, V, bench, cost_bps=cost_bps, min_turnover_cr=min_turnover_cr)
    if "error" not in mom:
        mom["sensitivity"] = momentum_sensitivity(C, V, bench, cost_bps, min_turnover_cr)
    return {"generated_at": pd.Timestamp.now("UTC").isoformat(), "stocks": int(C.shape[1]), "cost_bps_per_side": cost_bps,
            "momentum": mom, "meanrev": meanrev_backtest(C, V, bench, cost_bps=cost_bps, min_turnover_cr=min_turnover_cr),
            "assumptions": ["Universe = today's Nifty 250 members (survivorship bias: stocks that fell out earlier are missing, which flatters results).",
                            "Window = the cached price history (about 4 years); momentum needs 13 months of warm-up, so about 3 years are testable.",
                            f"Costs: {cost_bps:.0f} bps per side (assumption: brokerage, STT, charges, slippage). No taxes, no price impact.",
                            "Momentum: equal-weight top 25 by 12-1 return, rebalanced at each month-end, held one month.",
                            "Mean reversion: signal at the close, entry at the NEXT close, exits at 20-day average / RSI above 50 / 8% stop / 10 sessions; at most 10 positions, each 10% of equity.",
                            "Past results of rules fitted to the same data window are not evidence of future returns."]}
