"""Stock deep-dive for Table 3: peers, index, 6-month moves, volume, news and the Yes/No verdict.

Everything is deterministic and derived from fetched numbers (no LLM).  Yahoo does the fetching,
so each candidate index ticker is tried in order and the one actually used is reported.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backend import technicals as TECH
from backend.bqfv import engine as E

ALIASES = {"MANFORCE": "MANKIND", "MANKIND PHARMA": "MANKIND"}   # Manforce is a Mankind Pharma brand
PEER_HINTS = {
    "MANKIND": ["SUNPHARMA", "CIPLA", "TORNTPHARM", "ALKEM", "ZYDUSLIFE", "LUPIN", "DRREDDY"],
    "SUNPHARMA": ["CIPLA", "DRREDDY", "LUPIN", "TORNTPHARM"], "CIPLA": ["SUNPHARMA", "DRREDDY", "LUPIN", "ZYDUSLIFE"],
    "TCS": ["INFY", "HCLTECH", "WIPRO", "TECHM"], "INFY": ["TCS", "HCLTECH", "WIPRO", "TECHM"],
    "HDFCBANK": ["ICICIBANK", "KOTAKBANK", "AXISBANK", "SBIN"], "ICICIBANK": ["HDFCBANK", "AXISBANK", "KOTAKBANK", "SBIN"],
    "MARUTI": ["M&M", "TATAMOTORS", "BAJAJ-AUTO", "EICHERMOT"], "ITC": ["HINDUNILVR", "NESTLEIND", "BRITANNIA", "DABUR"],
}
# candidate Yahoo tickers per sector, tried in order (first with data wins)
SECTOR_INDEX = {
    "Healthcare": [("Nifty Healthcare", "NIFTY_HEALTHCARE.NS"), ("Nifty Healthcare", "^CNXHEALTH"), ("Nifty Pharma", "^CNXPHARMA")],
    "Technology": [("Nifty IT", "^CNXIT")],
    "Financial Services": [("Nifty Financial Services", "NIFTY_FIN_SERVICE.NS"), ("Nifty Financial Services", "^CNXFIN"), ("Nifty Bank", "^NSEBANK")],
    "Consumer Defensive": [("Nifty FMCG", "^CNXFMCG")],
    "Consumer Cyclical": [("Nifty Auto", "^CNXAUTO"), ("Nifty India Consumption", "^CNXCONSUM")],
    "Energy": [("Nifty Energy", "^CNXENERGY")],
    "Basic Materials": [("Nifty Metal", "^CNXMETAL")],
    "Industrials": [("Nifty Infrastructure", "^CNXINFRA")],
    "Utilities": [("Nifty Energy", "^CNXENERGY")],
    "Real Estate": [("Nifty Realty", "^CNXREALTY")],
    "Communication Services": [("Nifty Media", "^CNXMEDIA")],
}
BROAD = [("Nifty 50", "^NSEI"), ("Nifty 500", "^CRSLDX")]
POS = ("surge", "jump", "rally", "gain", "beat", "record", "upgrade", "outperform", "profit rises", "growth", "strong",
       "buy", "wins", "approval", "approves", "expands", "raises", "bullish", "launch", "order win", "dividend")
NEG = ("fall", "falls", "drop", "slump", "plunge", "miss", "downgrade", "cut", "loss", "probe", "raid", "penalty", "fine",
       "weak", "decline", "sell", "ban", "recall", "fraud", "default", "warning", "lawsuit", "resign", "bearish", "tax demand")


# ---------------------------------------------------------------------------------------------
def resolve_symbol(q: str, universe_df: pd.DataFrame) -> tuple[str | None, str | None]:
    """Return (symbol, note).  Accepts ticker, company-name fragment or a brand alias such as Manforce."""
    raw = q.strip().upper().replace(".NS", "")
    note = None
    if raw in ALIASES:
        note = f"'{q.strip()}' is a Mankind Pharma brand - analysing the listed company {ALIASES[raw]}."
        raw = ALIASES[raw]
    syms = set(universe_df["symbol"].str.upper())
    if raw in syms:
        return raw, note
    m = universe_df[universe_df["name"].str.upper().str.contains(re.escape(raw), na=False)]
    if len(m):
        return m.iloc[0]["symbol"], note
    return (raw if raw else None), (note or "Not found in the bundled/live Nifty 250 list")


def _download(tickers: list[str], period: str = "1y") -> dict[str, pd.DataFrame]:
    """Daily Close+Volume per ticker.  Delegates to the shared downloader, which handles the single-ticker
    MultiIndex layout (the cause of 'index used: none available' in the first version)."""
    from backend.prices import download_history
    return download_history(tickers, period=period)


def pick_index(candidates: list[tuple[str, str]], downloader=None) -> tuple[str | None, str | None, pd.DataFrame | None]:
    downloader = downloader or _download
    for name, tk in candidates:
        d = downloader([tk]).get(tk)
        if d is not None and len(d) > 60:
            return name, tk, d
    return None, None, None


def returns_table(close: pd.Series) -> dict:
    """Cumulative 1M..6M returns and month-by-month moves, using calendar-month offsets from the last bar."""
    close = close.dropna()
    last_dt, last = close.index[-1], float(close.iloc[-1])
    pts = []
    for k in range(0, 7):
        dt = last_dt - pd.DateOffset(months=k)
        sub = close[close.index <= dt]
        pts.append(float(sub.iloc[-1]) if len(sub) else None)
    cum, mon = {}, {}
    for k in range(1, 7):
        cum[f"{k}M"] = (last / pts[k] - 1) * 100 if pts[k] else None
        mon[f"M-{k}"] = (pts[k - 1] / pts[k] - 1) * 100 if pts[k] and pts[k - 1] else None
    return {"cumulative": cum, "monthly": mon, "last_price": last, "as_of": str(last_dt.date())}


def risk_stats(close: pd.Series) -> dict:
    c = close.dropna().iloc[-126:]
    r = c.pct_change().dropna()
    if len(r) < 20:
        return {}
    vol = float(r.std() * math.sqrt(252) * 100)
    dd = float(((c / c.cummax()) - 1).min() * 100)
    ret = float((c.iloc[-1] / c.iloc[0] - 1) * 100)
    return {"vol_pct": round(vol, 1), "max_drawdown_pct": round(dd, 1), "ret_6m_pct": round(ret, 1),
            "return_per_risk": round(ret / vol, 2) if vol else None}


def volume_analysis(df: pd.DataFrame) -> dict:
    v, c = df["Volume"].astype(float), df["Close"].astype(float)
    if len(df) < 60:
        return {}
    a5, a20, a90 = float(v.iloc[-5:].mean()), float(v.iloc[-20:].mean()), float(v.iloc[-90:].mean())
    chg = c.pct_change()
    last20 = pd.DataFrame({"v": v.iloc[-20:], "chg": chg.iloc[-20:]})
    up, dn = float(last20[last20.chg > 0].v.sum()), float(last20[last20.chg < 0].v.sum())
    big = last20.sort_values("v", ascending=False).iloc[0]
    ratio = a20 / a90 if a90 else None
    udr = up / dn if dn else None
    if udr and udr >= 1.15:
        tone = "accumulation (more volume on up days)"
    elif udr and udr <= 0.87:
        tone = "distribution (more volume on down days)"
    else:
        tone = "balanced"
    return {"avg5": round(a5), "avg20": round(a20), "avg90": round(a90), "ratio_20_vs_90": round(ratio, 2) if ratio else None,
            "up_down_volume_ratio": round(udr, 2) if udr else None, "tone": tone,
            "peak_day": {"date": str(big.name.date()), "volume": round(float(big.v)), "price_change_pct": round(float(big.chg) * 100, 2)},
            "last_volume": round(float(v.iloc[-1])), "last_vs_avg20": round(float(v.iloc[-1]) / a20, 2) if a20 else None}


def parse_news(items: list, limit: int = 8) -> dict:
    rows = []
    for it in items or []:
        c = it.get("content") if isinstance(it.get("content"), dict) else it
        title = c.get("title") or it.get("title")
        if not title:
            continue
        link = (c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) else it.get("link")
        pub = c.get("pubDate") or it.get("providerPublishTime")
        if isinstance(pub, (int, float)):
            pub = datetime.fromtimestamp(pub, tz=timezone.utc).strftime("%Y-%m-%d")
        prov = (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else it.get("publisher")
        t = title.lower()
        p, n = sum(k in t for k in POS), sum(k in t for k in NEG)
        rows.append({"title": title, "date": (pub or "")[:10], "source": prov, "url": link,
                     "tone": "positive" if p > n else "negative" if n > p else "neutral"})
    rows = rows[:limit]
    pos, neg = sum(r["tone"] == "positive" for r in rows), sum(r["tone"] == "negative" for r in rows)
    net = "positive" if pos > neg else "negative" if neg > pos else "neutral"
    return {"items": rows, "positive": pos, "negative": neg, "net": net,
            "note": "Headline tone is a simple keyword heuristic - read the stories before acting."}


def fetch_news(sym: str) -> list:
    try:
        import yfinance as yf
        return yf.Ticker(sym + ".NS").news or []
    except Exception:
        return []


# ---------------------------------------------------------------------------------------------
def choose_peers(sym: str, rec: dict, lookup: dict | None, uni: pd.DataFrame, user_peers: list[str] | None, n: int = 3) -> tuple[list[str], str]:
    valid = set(uni["symbol"])
    if user_peers:
        return [p.upper() for p in user_peers if p.upper() != sym][:n], "chosen by you"
    hints = [p for p in PEER_HINTS.get(sym, []) if p in valid and p != sym]
    if lookup:
        same = [(abs(math.log((v.get("mcap_cr") or 1) / (rec.get("mcap_cr") or 1))), s) for s, v in lookup.items()
                if s != sym and v.get("industry") == rec.get("industry") and v.get("mcap_cr")]
        if not same:
            same = [(abs(math.log((v.get("mcap_cr") or 1) / (rec.get("mcap_cr") or 1))), s) for s, v in lookup.items()
                    if s != sym and v.get("sector") == rec.get("sector") and v.get("mcap_cr")]
        same.sort()
        auto = [s for _, s in same]
        if hints:
            return (hints + [s for s in auto if s not in hints])[:n], "curated competitors, topped up by closest market-cap peers in the same industry"
        return auto[:n], "closest market-cap peers in the same industry (Nifty 250)"
    if hints:
        return hints[:n], "curated competitors"
    ind = rec.get("nse_industry") or ""
    same = uni[(uni["nse_sector"] == ind) & (uni["symbol"] != sym)]["symbol"].tolist() if ind else []
    return same[:n], "same NSE industry in the Nifty 250 list"


def pct(x):
    return None if x is None else round(x, 1)


def analyze(sym: str, uni: pd.DataFrame, lookup: dict | None = None, user_peers: list[str] | None = None,
            index_ticker: str | None = None, downloader=None, news_fn=None, fetcher=None,
            cfg: E.Cfg | None = None, medians: dict | None = None) -> dict:
    downloader, news_fn, fetcher = downloader or _download, news_fn or fetch_news, fetcher or E.fetch_one
    cfg = cfg or E.Cfg()
    base = (lookup or {}).get(sym)
    rec = fetcher(sym)                                    # fresh fundamentals for the deep-dive stock
    if rec.get("error") and not base:
        raise ValueError(f"No Yahoo fundamentals for {sym}: {rec['error']}")
    if rec.get("error") and base:                       # fall back to the last scan's numbers for the scoring
        rec = {**base, **{k: v for k, v in rec.items() if k != "error"}}
    row = uni[uni["symbol"] == sym]
    rec["symbol"] = sym
    E.fill_meta(rec, row.iloc[0]["name"] if len(row) else None, row.iloc[0]["nse_sector"] if len(row) else None)
    own = downloader([sym + ".NS"], period="3y").get(sym + ".NS")           # live price + the stock's own history (reused below)
    if own is not None and len(own):
        c = own["Close"].dropna()
        E.apply_price(rec, {"price": round(float(c.iloc[-1]), 2), "date": str(c.index[-1].date()),
                            "change_pct": round((float(c.iloc[-1]) / float(c.iloc[-2]) - 1) * 100, 2) if len(c) > 1 else None})
    t1, t2 = E.score_table(rec, 1, cfg), E.score_table(rec, 2, cfg)
    med = medians or E.sector_medians({s: {**v, "sector": v.get("sector")} for s, v in (lookup or {}).items()} or {sym: rec})
    val = E.valuation(rec, med, cfg)

    peers, peer_how = choose_peers(sym, rec, lookup, uni, user_peers)
    if index_ticker:
        idx_cands = [("Custom index", index_ticker)]
    else:
        idx_cands = SECTOR_INDEX.get(rec.get("sector"), [])
    idx_name, idx_tk, idx_df = pick_index(idx_cands, downloader) if idx_cands else (None, None, None)
    broad_name, broad_tk, broad_df = pick_index(BROAD, downloader)

    tick = [s + ".NS" for s in peers]
    px = downloader(tick) if tick else {}
    if own is not None:
        px[sym + ".NS"] = own
    if sym + ".NS" not in px:
        raise ValueError(f"No price history from Yahoo for {sym}.NS")
    series = {}
    for s in [sym] + peers:
        d = px.get(s + ".NS")
        if d is not None and len(d) > 60:
            series[s] = d
    perf = {s: returns_table(d["Close"]) for s, d in series.items()}
    idx_perf = returns_table(idx_df["Close"]) if idx_df is not None else None
    broad_perf = returns_table(broad_df["Close"]) if broad_df is not None else None
    risk = {s: risk_stats(d["Close"]) for s, d in series.items()}
    idx_risk = risk_stats(idx_df["Close"]) if idx_df is not None else {}
    broad_risk = risk_stats(broad_df["Close"]) if broad_df is not None else {}
    vol = volume_analysis(series[sym])
    news = parse_news(news_fn(sym))

    me = perf[sym]["cumulative"]
    peer_6m = [perf[p]["cumulative"]["6M"] for p in peers if p in perf and perf[p]["cumulative"]["6M"] is not None]
    peer_med_6m = float(np.median(peer_6m)) if peer_6m else None
    ref = idx_perf or broad_perf
    ref_name = idx_name if idx_perf else broad_name
    ref_risk = idx_risk if idx_perf else broad_risk

    gates = []
    def gate(name, ok, detail, kind="fundamental"):
        gates.append({"name": name, "pass": None if ok is None else bool(ok), "detail": detail, "kind": kind})
    gate("Business Quality (Table 1) passed", t1["pass"], f"{t1['passed']}/{t1['evaluated']} criteria passed, score {t1['score']}")
    gate("Financial Health (Table 2) passed", t2["pass"], f"{t2['passed']}/{t2['evaluated']} criteria passed, score {t2['score']}")
    gate("Valuation reasonable vs sector (Table 3)", val["pass"], f"valuation score {val['score']} (needs >= {cfg.t3_min_score:.0f})")
    if ref and me.get("6M") is not None and ref["cumulative"]["6M"] is not None:
        d6 = me["6M"] - ref["cumulative"]["6M"]
        gate(f"6M return beats {ref_name}", d6 > 0, f"{me['6M']:.1f}% vs {ref['cumulative']['6M']:.1f}% ({d6:+.1f} pts)", "market")
    else:
        gate("6M return beats sector index", None, "index data unavailable", "market")
    if ref and me.get("3M") is not None and ref["cumulative"]["3M"] is not None:
        d3 = me["3M"] - ref["cumulative"]["3M"]
        gate(f"3M momentum beats {ref_name}", d3 > 0, f"{me['3M']:.1f}% vs {ref['cumulative']['3M']:.1f}% ({d3:+.1f} pts)", "market")
    else:
        gate("3M momentum beats sector index", None, "index data unavailable", "market")
    if peer_med_6m is not None and me.get("6M") is not None:
        gate("6M return beats peer median", me["6M"] > peer_med_6m, f"{me['6M']:.1f}% vs peer median {peer_med_6m:.1f}%", "market")
    else:
        gate("6M return beats peer median", None, "peer data unavailable", "market")
    if vol:
        okv = (vol["up_down_volume_ratio"] or 0) >= 1.0 and (vol["ratio_20_vs_90"] or 0) >= 0.85
        gate("Volume supports the move", okv, f"{vol['tone']}; 20d avg is {vol['ratio_20_vs_90']}x the 90d avg", "market")
    else:
        gate("Volume supports the move", None, "volume data unavailable", "market")
    gate("News tone not negative", news["net"] != "negative" if news["items"] else None,
         f"{news['positive']} positive / {news['negative']} negative of {len(news['items'])} recent headlines", "market")

    fund_ok = all(g["pass"] for g in gates[:3])
    market_pass = sum(1 for g in gates[3:] if g["pass"])
    market_known = sum(1 for g in gates[3:] if g["pass"] is not None)
    market_need = math.ceil(0.5 * market_known) if market_known else 99
    verdict_yes = fund_ok and market_pass >= max(market_need, 1)
    blockers = [g["name"] for g in gates[:3] if not g["pass"]]
    if fund_ok and not verdict_yes:
        blockers.append(f"only {market_pass}/{market_known} market-confirmation checks passed (need {market_need})")

    # stock vs index
    choice = None
    if ref and me.get("6M") is not None:
        excess = me["6M"] - ref["cumulative"]["6M"]
        rpr_s, rpr_i = risk[sym].get("return_per_risk"), ref_risk.get("return_per_risk")
        better_risk = (rpr_s is not None and rpr_i is not None and (rpr_s >= 0.9 * rpr_i if rpr_i > 0 else rpr_s >= rpr_i))
        pick = "STOCK" if (excess > 2 and better_risk) else "INDEX" if (excess < 0 or not better_risk) else "EITHER (edge is small)"
        choice = {"pick": pick, "excess_6m_pts": round(excess, 1), "stock_return_per_risk": rpr_s, "index_return_per_risk": rpr_i,
                  "index_name": ref_name,
                  "why": f"Stock {me['6M']:.1f}% vs {ref_name} {ref['cumulative']['6M']:.1f}% over 6M "
                         f"({excess:+.1f} pts); return per unit of volatility {rpr_s} vs {rpr_i}. "
                         + ("The stock earned its extra risk." if pick == "STOCK" else
                            "The index delivered similar-or-better risk-adjusted return, so the index is the safer way to own this theme."
                            if pick == "INDEX" else "Stock leads slightly but not by enough to clearly justify single-stock risk.")}

    reasons_for = [g["name"] + " - " + g["detail"] for g in gates if g["pass"]]
    reasons_against = [g["name"] + " - " + g["detail"] for g in gates if g["pass"] is False]
    return {
        "symbol": sym, "name": rec.get("name"), "sector": rec.get("sector"), "industry": rec.get("industry"),
        "price": rec.get("price"), "day_change_pct": rec.get("day_change_pct"), "price_date": rec.get("price_date"),
        "mcap_cr": rec.get("mcap_cr"),
        "stage": {"t1": {k: t1[k] for k in ("score", "pass", "passed", "evaluated", "need", "coverage", "failed")} | {"rows": t1["rows"]},
                  "t2": {k: t2[k] for k in ("score", "pass", "passed", "evaluated", "need", "coverage", "failed")} | {"rows": t2["rows"]},
                  "t3": val},
        "in_scan": {"in_table1": bool(base and base.get("in_t1")), "in_table2": bool(base and base.get("in_t2")),
                    "in_table3": bool(base and base.get("in_t3"))} if base else None,
        "peers": peers, "peers_how": peer_how,
        "performance": {"stock": perf[sym], "peers": {p: perf[p] for p in peers if p in perf},
                        "index": idx_perf, "index_name": idx_name, "index_ticker": idx_tk,
                        "broad": broad_perf, "broad_name": broad_name, "peer_median_6m": pct(peer_med_6m)},
        "risk": {"stock": risk[sym], "peers": {p: risk[p] for p in peers if p in risk}, "index": idx_risk, "broad": broad_risk},
        "volume": vol, "news": news, "gates": gates,
        "technicals": TECH.snapshot(series[sym]) if len(series[sym]) > 40 else None,
        "verdict": {"answer": "YES" if verdict_yes else "NO", "fundamentals_ok": fund_ok,
                    "market_checks": f"{market_pass}/{market_known}", "blockers": blockers,
                    "reasons_for": reasons_for, "reasons_against": reasons_against},
        "stock_vs_index": choice,
        "notes": ["Screening output from public Yahoo data - not investment advice; I am not a financial advisor.",
                  "Thresholds are the PDF's starting points; compare with sector peers and read the latest annual report/results."],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
