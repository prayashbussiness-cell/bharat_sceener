"""Business Quality -> Financial Health -> Valuation screener (Nifty 250 only).

Built from the "Stock Analysis & Screening Guide" PDF:
  Table 1  (Business Quality)  7 fundamental ratios (+ Sales Growth from the PDF's 'five additional metrics')
  Table 2  (Financial Health)  15 advanced criteria  (+ CFO quality, FCF growth, current ratio)
  Table 3  (Valuation)         P/E, PEG, EV/EBITDA, P/B vs sector peers (PDF Stage 3)

Flow: Table 1 runs on every Nifty 250 stock -> stocks that pass go to Table 2 -> stocks that pass
go to Table 3.  Every table is scored per stock (0-100) and sorted top to bottom.

Scoring is deterministic and auditable (no LLM):
  * each criterion carries the PDF's usefulness rating (1-10) as its weight
  * pass  -> full weight;  fail -> up to 50% partial credit by closeness;  n/a -> excluded
  * score = earned weight / applicable weight * 100
Thresholds are the PDF's starting points.  Banks/NBFCs skip the industrial-company metrics the PDF
says do not translate (leverage, margins, current ratio, cash-flow ratios).
Independent of the other screeners: shares only the universe loader and small parsing helpers.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import pandas as pd

from backend.engine_core import load_universe, _pick, _at, _cagr

DATA_DIR = os.environ.get("BQFV_DATA_DIR", "data")
FUND_CACHE = os.path.join(DATA_DIR, "bqfv_fundamentals_cache.json")
CACHE_HOURS = float(os.environ.get("BQFV_CACHE_HOURS", "12"))
INDIA_CORP_TAX = 0.2517          # new-regime corporate tax (used for the 'effective tax' rule + NOPAT fallback)
FIN_SECTORS = {"Financial Services"}
INSURERS = {"HDFCLIFE", "SBILIFE", "ICICIPRULI", "ICICIGI", "LICI", "NIACL", "GICRE", "STARHEALTH", "NIVABUPA", "MAXFIN"}
BANK_CSV = os.environ.get("BANK_DATA_CSV", os.path.join(DATA_DIR, "bank_asset_quality.csv"))
# Financials without a lending balance sheet (exchanges, depositories, AMCs, registrars, brokers): the PDF's
# leverage/margin/cash-flow ratios DO apply to them, so they are not given the bank/NBFC exemption.
ASSET_LIGHT_FIN = {"BSE", "MCX", "CDSL", "CAMS", "KFINTECH", "HDFCAMC", "NAM-INDIA", "ICICIAMC", "UTIAMC", "ANGELONE",
                   "360ONE", "NUVAMA", "MOTILALOFS", "IIFL", "ANANDRATHI", "NSDL"}
CACHE_V = 2                      # bump when the cached record layout changes (v2 adds raw valuation inputs)
# NSE industry (from the Nifty 250 list, always available) -> the sector names used by the rules and index map.
NSE_TO_SECTOR = {
    "Healthcare": "Healthcare", "Financial Services": "Financial Services", "Information Technology": "Technology",
    "Fast Moving Consumer Goods": "Consumer Defensive", "Automobile": "Consumer Cyclical",
    "Automobile and Auto Components": "Consumer Cyclical", "Consumer Durables": "Consumer Cyclical",
    "Consumer Services": "Consumer Cyclical", "Textiles": "Consumer Cyclical", "Oil Gas & Consumable Fuels": "Energy",
    "Power": "Utilities", "Metals & Mining": "Basic Materials", "Chemicals": "Basic Materials",
    "Construction Materials": "Basic Materials", "Forest Materials": "Basic Materials", "Capital Goods": "Industrials",
    "Construction": "Industrials", "Services": "Industrials", "Diversified": "Industrials", "Realty": "Real Estate",
    "Telecommunication": "Communication Services", "Media Entertainment & Publication": "Communication Services",
}


@dataclass
class Cfg:
    t1_min_share: float = float(os.environ.get("BQFV_T1_MIN_SHARE", "0.70"))   # share of applicable criteria that must pass
    t2_min_share: float = float(os.environ.get("BQFV_T2_MIN_SHARE", "0.60"))
    min_coverage: float = 0.60                                                   # share of applicable weight with data
    t3_min_score: float = float(os.environ.get("BQFV_T3_MIN_SCORE", "50"))
    max_workers: int = int(os.environ.get("BQFV_WORKERS", "10"))


# key, label, table, formula, op, thr, unit, rating(weight), fin_skip, extra
def C(*a):
    d = dict(zip(("key", "label", "table", "formula", "op", "thr", "unit", "w", "fin_skip", "extra", "scope"), a))
    d.setdefault("scope", "all")          # "lender" = bank/NBFC-only criterion (skipped for everyone else)
    return d
CRITERIA = [
    # ---- Table 1 : Business Quality -------------------------------------------------------
    C("pe", "P/E Ratio", 1, "Price per Share / EPS", "lt", 20, "x", 8, False, False),
    C("roic", "ROIC", 1, "NOPAT / Invested Capital", "gt", 0.15, "%", 10, True, False),
    C("de1", "Debt-to-Equity", 1, "Total Debt / Shareholders' Equity", "lt", 1.0, "x", 9, True, False),
    C("eps_cagr", "EPS Growth (multi-year CAGR)", 1, "CAGR of diluted EPS", "gt", 0.10, "%", 9, False, False),
    C("roe", "ROE", 1, "Net Income / Shareholders' Equity", "gt", 0.15, "%", 9, False, False),
    C("ebit_margin", "EBIT Margin", 1, "EBIT / Revenue", "gt", 0.10, "%", 9, True, False),
    C("gross_margin", "Gross Margin", 1, "(Revenue - COGS) / Revenue", "gt", 0.40, "%", 8, True, False),
    C("sales_cagr", "Sales Growth (multi-year CAGR) +", 1, "Revenue CAGR", "gt", 0.10, "%", 10, False, True),
    C("roa", "ROA (banks/NBFCs) +", 1, "Net Income / Total Assets", "gt", 0.01, "%", 9, False, True, "lender"),
    C("nii_cagr", "Net Interest Income growth (banks/NBFCs) +", 1, "CAGR of net interest income", "gt", 0.10, "%", 9, False, True, "lender"),
    # ---- Table 2 : Financial Health -------------------------------------------------------
    C("op_margin", "Operating Margin", 2, "Operating Income / Revenue", "gt", 0.25, "%", 9, True, False),
    C("sm_ratio", "Sales & Marketing Ratio", 2, "S&M Expense / Gross Profit", "lt", 0.35, "%", 7, True, False),
    C("rd_ratio", "Innovation Spend Ratio", 2, "R&D Expense / Revenue", "lt", 0.20, "%", 7, True, False),
    C("da_ratio", "Amortization / Depreciation Ratio", 2, "(Amort + Depr) / Operating Profit", "lt", 0.12, "%", 6, True, False),
    C("int_cov", "Interest Coverage", 2, "EBIT / Interest Expense", "gt", 5.0, "x", 10, True, False),
    C("tax_rate", "Effective Tax Rate", 2, "Income Tax / Pre-tax Income", "lt", INDIA_CORP_TAX, "%", 5, False, False),
    C("profit_margin", "Profit Margin", 2, "Net Income / Revenue", "gt", 0.15, "%", 9, False, False),
    C("eps_trend", "EPS Trend", 2, "Positive, steady EPS growth", "bool", None, "", 10, False, False),
    C("cash_ratio", "Liquidity Cushion", 2, "Cash / Short-term Liabilities", "gt", 1.2, "x", 8, True, False),
    C("de2", "Debt-to-Equity (strict)", 2, "Total Debt / Shareholders' Equity", "lt", 0.9, "x", 9, True, False),
    C("no_pref", "Preferred Shares", 2, "Zero preferred shares", "bool", None, "", 5, False, False),
    C("re_trend", "Retained Earnings", 2, "Upward trend across years", "bool", None, "", 8, False, False),
    C("buyback", "Buyback Indicator", 2, "Treasury shares / repurchases exist", "bool", None, "", 6, False, False),
    C("fcf_margin", "Free Cash Flow Margin", 2, "FCF / Revenue", "gt", 0.10, "%", 10, True, False),
    C("capex_int", "Capex Intensity", 2, "Capex / Operating Cash Flow", "lt", 0.20, "%", 7, True, False),
    C("cfo_ni", "Operating Cash-Flow Quality +", 2, "CFO / Net Income", "gt", 0.80, "x", 9, True, True),
    C("fcf_trend", "FCF Growth +", 2, "Multi-year FCF trend", "bool", None, "", 9, True, True),
    C("cur_ratio", "Current Ratio +", 2, "Current Assets / Current Liabilities", "gt", 1.5, "x", 8, True, True),
    C("gnpa", "Gross NPA (banks/NBFCs, from data file) +", 2, "Gross NPA / gross advances", "lt", 0.03, "%", 9, False, True, "lender"),
    C("nnpa", "Net NPA (banks/NBFCs, from data file) +", 2, "Net NPA / net advances", "lt", 0.01, "%", 9, False, True, "lender"),
    C("car", "Capital Adequacy Ratio (banks/NBFCs, from data file) +", 2, "Total CAR", "gt", 0.15, "%", 6, False, True, "lender"),
    C("nim", "Net Interest Margin (banks/NBFCs, from data file) +", 2, "NII / average earning assets", "gt", 0.03, "%", 7, False, True, "lender"),
]
BY_KEY = {c["key"]: c for c in CRITERIA}


# ---------------------------------------------------------------------------------------------
# Fundamentals
# ---------------------------------------------------------------------------------------------
def _ratio(a, b):
    return None if a is None or b in (None, 0) else a / b


def _trend_up(s: pd.Series | None, min_share: float = 0.75, need_positive_last: bool = False) -> bool | None:
    """s newest-first.  True when most year-on-year changes are up and last > first."""
    if s is None or len(s) < 3:
        return None
    v = [float(x) for x in s.iloc[::-1].tolist()]
    ups = sum(1 for i in range(1, len(v)) if v[i] > v[i - 1])
    ok = ups / (len(v) - 1) >= min_share and v[-1] > v[0]
    return bool(ok and (v[-1] > 0 or not need_positive_last))


def fetch_one(sym: str) -> dict:
    import yfinance as yf
    rec: dict = {"symbol": sym}
    try:
        t = yf.Ticker(sym + ".NS")
        try:
            info = t.get_info() or {}
        except Exception:
            info = {}
        isx, bs, cf = t.income_stmt, t.balance_sheet, t.cashflow
        rec.update(sector=info.get("sector") or "Unknown", industry=info.get("industry") or "Unknown",
                   name=info.get("longName") or info.get("shortName") or sym,
                   price=info.get("currentPrice") or info.get("regularMarketPrice"),
                   mcap_cr=(info["marketCap"] / 1e7) if info.get("marketCap") else None)

        rev = _pick(isx, ["Total Revenue", "Operating Revenue"])
        gp = _pick(isx, ["Gross Profit"])
        opi = _pick(isx, ["Operating Income"])
        ebit = _pick(isx, ["EBIT", "Operating Income"])
        ni = _pick(isx, ["Net Income", "Net Income Common Stockholders"])
        intr = _pick(isx, ["Interest Expense", "Interest Expense Non Operating"])
        eps = _pick(isx, ["Diluted EPS", "Basic EPS"])
        taxp = _pick(isx, ["Tax Provision"])
        pbt = _pick(isx, ["Pretax Income"])
        sm = _pick(isx, ["Selling And Marketing Expense"])
        rd = _pick(isx, ["Research And Development"])
        ebitda = _pick(isx, ["EBITDA", "Normalized EBITDA"])

        debt = _pick(bs, ["Total Debt"])
        eq = _pick(bs, ["Stockholders Equity", "Total Stockholder Equity", "Common Stock Equity"])
        cash = _pick(bs, ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"])
        cl = _pick(bs, ["Current Liabilities", "Total Current Liabilities"])
        ca = _pick(bs, ["Current Assets", "Total Current Assets"])
        re_ = _pick(bs, ["Retained Earnings"])
        pref = _pick(bs, ["Preferred Stock", "Preferred Shares Number", "Preferred Stock Equity"])
        treas = _pick(bs, ["Treasury Shares Number"])
        invcap = _pick(bs, ["Invested Capital"])
        shares_s = _pick(bs, ["Ordinary Shares Number", "Share Issued"])
        tassets = _pick(bs, ["Total Assets"])
        nii = _pick(isx, ["Net Interest Income"])

        cfo = _pick(cf, ["Operating Cash Flow", "Total Cash From Operating Activities"])
        capex = _pick(cf, ["Capital Expenditure"])
        fcf = _pick(cf, ["Free Cash Flow"])
        dep = _pick(cf, ["Depreciation And Amortization", "Depreciation Amortization Depletion", "Depreciation"])
        buy = _pick(cf, ["Repurchase Of Capital Stock", "Common Stock Payments"])

        rev0, ebit0, opi0, ni0 = _at(rev), _at(ebit), _at(opi), _at(ni)
        eq0, debt0, cash0 = _at(eq), _at(debt), _at(cash)
        cfo0, capex0 = _at(cfo), _at(capex)
        fcf0 = _at(fcf) if fcf is not None else (cfo0 + capex0 if cfo0 is not None and capex0 is not None else None)
        neg_eq = eq0 is not None and eq0 <= 0

        # effective tax (also used for NOPAT)
        tax = _ratio(_at(taxp), _at(pbt))
        tax_ok = tax if tax is not None and 0 <= tax <= 0.5 else None
        nopat = ebit0 * (1 - (tax_ok if tax_ok is not None else INDIA_CORP_TAX)) if ebit0 is not None else None
        ic = _at(invcap)
        if ic is None and eq0 is not None and debt0 is not None:
            ic = eq0 + debt0 - (cash0 or 0.0)

        eps0 = _at(eps)
        pe = info.get("trailingPE")
        if pe is None and rec["price"] and eps0:
            pe = rec["price"] / eps0
        if eps0 is not None and eps0 <= 0:
            pe = 999.0                                   # loss-making: fails the P/E rule
        n_eps = len(eps) - 1 if eps is not None else 0
        eps_cagr = _cagr(eps, min(3, n_eps)) if n_eps >= 2 else None
        n_rev = len(rev) - 1 if rev is not None else 0
        sales_cagr = _cagr(rev, min(4, n_rev)) if n_rev >= 2 else None

        int0 = abs(_at(intr) or 0.0)
        int_cov = (ebit0 / int0) if (ebit0 is not None and int0 > 0) else (99.0 if ebit0 and ebit0 > 0 else None)

        fcf_series = fcf
        if fcf_series is None and cfo is not None and capex is not None:
            fcf_series = (cfo + capex).dropna()

        bb = None
        if buy is not None and len(buy):
            bb = bool((buy < 0).any())   # repurchases are cash outflows (negative)
        if treas is not None and len(treas) and float(treas.iloc[0]) > 0:
            bb = True
        if bb is None and buy is None:
            bb = False

        rec.update(
            pe=pe, roic=_ratio(nopat, ic) if ic and ic > 0 else None,
            de1=(999.0 if neg_eq else _ratio(debt0, eq0)), de2=(999.0 if neg_eq else _ratio(debt0, eq0)),
            eps_cagr=eps_cagr, roe=info.get("returnOnEquity") if info.get("returnOnEquity") is not None else _ratio(ni0, eq0),
            ebit_margin=_ratio(ebit0, rev0), gross_margin=_ratio(_at(gp), rev0) if gp is not None else info.get("grossMargins"),
            sales_cagr=sales_cagr, op_margin=_ratio(opi0, rev0),
            sm_ratio=_ratio(abs(_at(sm)), _at(gp)) if sm is not None and gp is not None else None,
            rd_ratio=_ratio(abs(_at(rd)), rev0) if rd is not None else None,
            da_ratio=_ratio(abs(_at(dep)), opi0) if dep is not None and opi0 and opi0 > 0 else None,
            int_cov=int_cov, tax_rate=tax_ok, profit_margin=_ratio(ni0, rev0),
            eps_trend=_trend_up(eps, need_positive_last=True),
            cash_ratio=_ratio(cash0, _at(cl)),
            no_pref=(True if pref is None else not (float(pref.iloc[0]) > 0)),
            re_trend=_trend_up(re_), buyback=bb,
            fcf_margin=_ratio(fcf0, rev0), capex_int=_ratio(abs(capex0), cfo0) if capex0 is not None and cfo0 and cfo0 > 0 else None,
            cfo_ni=_ratio(cfo0, ni0) if ni0 and ni0 > 0 else None,
            fcf_trend=_trend_up(fcf_series, min_share=0.5, need_positive_last=True),
            cur_ratio=_ratio(_at(ca), _at(cl)),
            # valuation inputs
            ev_ebitda=info.get("enterpriseToEbitda"), pb=info.get("priceToBook"),
            eps_growth_pct=(eps_cagr * 100 if eps_cagr is not None else None),
            roa=_ratio(ni0, _at(tassets)), nii_cagr=(_cagr(nii, min(3, len(nii) - 1)) if nii is not None and len(nii) >= 3 else None),
            eps0=eps0, shares=_at(shares_s), equity0=eq0, debt0=debt0, cash0=cash0, ebitda0=_at(ebitda),
            pass_through={"neg_equity": neg_eq, "years_of_data": int(n_rev + 1) if rev is not None else 0},
        )
        rec["peg"] = (pe / rec["eps_growth_pct"]) if (pe and pe != 999.0 and rec["eps_growth_pct"] and rec["eps_growth_pct"] > 0) else None
    except Exception as e:                                              # isolate per-symbol failures
        rec["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return rec


def _load_cache() -> dict:
    try:
        with open(FUND_CACHE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(c: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(FUND_CACHE, "w") as f:
        json.dump(c, f, default=str)


def fetch_fundamentals(symbols: list[str], cfg: Cfg, log=print, fetcher=fetch_one) -> dict[str, dict]:
    cache, now, out, todo = _load_cache(), time.time(), {}, []
    for s in symbols:
        c = cache.get(s)
        if c and c.get("_v") == CACHE_V and now - c.get("_ts", 0) < CACHE_HOURS * 3600 and not c.get("error"):
            out[s] = c
        else:
            todo.append(s)
    log(f"Loaded {len(out)} cached fundamentals; downloading fundamentals for {len(todo)}")
    done = 0
    with ThreadPoolExecutor(max_workers=cfg.max_workers) as ex:
        futs = {ex.submit(fetcher, s): s for s in todo}
        for f in as_completed(futs):
            r = f.result()
            r["_ts"], r["_v"] = now, CACHE_V
            out[r["symbol"]] = r
            cache[r["symbol"]] = r
            done += 1
            if done % 25 == 0 or done == len(todo):
                log(f"fundamentals {done}/{len(todo)}")
    if todo:
        _save_cache(cache)
    return out


# ---------------------------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------------------------
def is_lender(rec: dict) -> bool:
    return rec.get("sector") in FIN_SECTORS and rec.get("fin_type") == "lender"


def eval_criterion(c: dict, rec: dict) -> dict:
    v = rec.get(c["key"])
    fin = rec.get("sector") in FIN_SECTORS and rec.get("fin_type") != "asset_light"
    out = {"key": c["key"], "label": c["label"], "formula": c["formula"], "op": c["op"], "thr": c["thr"],
           "unit": c["unit"], "w": c["w"], "extra": c["extra"], "value": v, "status": "na", "credit": 0.0}
    if c.get("scope") == "lender" and not is_lender(rec):
        out["note"] = "Banks/NBFCs only"
        out["status"] = "skip"
        return out
    if c["fin_skip"] and fin:
        out["note"] = "Not meaningful for banks/NBFCs (PDF: use sector-specific measures)"
        out["status"] = "skip"
        return out
    if v is None:
        out["note"] = "No data from Yahoo"
        return out
    if c["op"] == "bool":
        out["status"], out["credit"] = ("pass", 1.0) if v else ("fail", 0.0)
        return out
    thr = c["thr"]
    if c["op"] == "gt":
        ok = v > thr
        part = max(0.0, min(v / thr, 1.0)) * 0.5 if v > 0 else 0.0
    else:
        ok = 0 < v < thr or (v <= 0 and c["key"] in ("tax_rate", "sm_ratio", "rd_ratio", "da_ratio", "capex_int"))
        part = max(0.0, min(thr / v, 1.0)) * 0.5 if v > 0 else 0.0
    out["status"], out["credit"] = ("pass", 1.0) if ok else ("fail", part)
    return out


def score_table(rec: dict, table: int, cfg: Cfg) -> dict:
    rows = [eval_criterion(c, rec) for c in CRITERIA if c["table"] == table]
    app = [r for r in rows if r["status"] != "skip"]
    with_data = [r for r in app if r["status"] != "na"]
    w_app = sum(r["w"] for r in app) or 1
    w_data = sum(r["w"] for r in with_data)
    score = sum(r["w"] * r["credit"] for r in with_data) / w_data * 100 if w_data else 0.0
    passed = sum(1 for r in with_data if r["status"] == "pass")
    share = cfg.t1_min_share if table == 1 else cfg.t2_min_share
    need = math.ceil(share * len(with_data)) if with_data else 99
    coverage = w_data / w_app
    # coverage-adjusted score so thin-data stocks don't outrank fully-measured ones
    adj = score * (0.5 + 0.5 * coverage)
    return {"rows": rows, "score": round(adj, 1), "raw_score": round(score, 1), "passed": passed, "evaluated": len(with_data),
            "applicable": len(app), "need": need, "coverage": round(coverage, 2),
            "pass": bool(with_data and coverage >= cfg.min_coverage and passed >= need),
            "failed": [r["label"] for r in with_data if r["status"] == "fail"]}


def sector_medians(recs: dict[str, dict]) -> dict:
    df = pd.DataFrame([r for r in recs.values() if not r.get("error")])
    out = {"_all": {}}
    lend = df[df.get("fin_type") == "lender"] if "fin_type" in df else df.iloc[0:0]
    if len(lend) >= 4:
        out["_lenders"] = {}
        for col in ("pe", "pb", "pb_roe"):
            if col in lend:
                d = lend[(lend[col].notna()) & (lend[col] > 0) & (lend[col] < 500)]
                if len(d) >= 4:
                    out["_lenders"][col] = float(d[col].median())
    for col in ("pe", "ev_ebitda", "pb"):
        if col not in df:
            continue
        d = df[(df[col].notna()) & (df[col] > 0) & (df[col] < 500)]
        out["_all"][col] = float(d[col].median()) if len(d) else None
        for sec, g in d.groupby("sector"):
            if len(g) >= 4:
                out.setdefault(sec, {})[col] = float(g[col].median())
    return out


def valuation(rec: dict, med: dict, cfg: Cfg) -> dict:
    sec = rec.get("sector")
    lender = is_lender(rec) and bool(med.get("_lenders"))
    ref = (med.get("_lenders") if lender else med.get(sec)) or {}
    rows, earned, tot = [], 0.0, 0.0
    spec = [("pe", "P/E vs sector median", 3), ("peg", "PEG (< 2)", 3),
            ("ev_ebitda", "EV/EBITDA vs sector median", 2), ("pb", "P/B vs sector median", 2)]
    if is_lender(rec):
        spec.append(("pb_roe", "P/B per ROE point vs lenders' median", 3))
    for key, label, w in spec:
        v = rec.get(key)
        row = {"key": key, "label": label, "value": v, "w": w, "status": "na", "credit": 0.0}
        if key == "ev_ebitda" and sec in FIN_SECTORS and rec.get("fin_type") != "asset_light":
            row["status"], row["note"] = "skip", "Not meaningful for banks/NBFCs (use P/B with ROE)"
            rows.append(row)
            continue
        if key == "peg":
            row["thr"], row["ref"] = 2.0, None
            if v is not None:
                row["status"] = "pass" if v < 2 else "fail"
                row["credit"] = 1.0 if v < 2 else max(0.0, 1 - (v - 2) / 2) * 0.5
            else:
                row["note"] = "Needs positive, sustainable EPS growth"
        else:
            m = ref.get(key) or med["_all"].get(key) or (None if key == "pb_roe" else None)
            row["ref"] = m
            row["ref_scope"] = ("lenders" if lender else "sector") if ref.get(key) else "Nifty 250"
            if v is not None and v > 0 and v < 500 and m:
                rel = v / m
                row["rel"] = round(rel, 2)
                row["status"] = "pass" if rel <= 1.10 else "fail"
                row["credit"] = 1.0 if rel <= 1.10 else max(0.0, 1 - (rel - 1.10) / 0.9) * 0.5
            elif v == 999.0:
                row["status"], row["note"] = "fail", "Loss-making"
        if row["status"] not in ("na", "skip"):
            earned += w * row["credit"]; tot += w
        rows.append(row)
    score = earned / tot * 100 if tot else 0.0
    return {"rows": rows, "score": round(score, 1), "pass": bool(tot and score >= cfg.t3_min_score)}


def compact(rec: dict) -> dict:
    keep = ("symbol", "name", "sector", "industry", "nse_industry", "price", "day_change_pct", "price_date", "mcap_cr",
            "pe", "peg", "ev_ebitda", "pb")
    return {k: rec.get(k) for k in keep}


def load_bank_data(path: str | None = None) -> dict[str, dict]:
    """Optional user-maintained CSV with asset-quality numbers Yahoo does not provide.
    Columns: symbol,gnpa_pct,nnpa_pct,car_pct,nim_pct,as_of   (percent numbers, e.g. 2.1 for 2.1%)."""
    import csv
    p = path or os.environ.get("BANK_DATA_CSV") or os.path.join(DATA_DIR, "bank_asset_quality.csv")
    out: dict[str, dict] = {}
    try:
        with open(p, newline="") as f:
            lines = [ln for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
            for r in csv.DictReader(lines):
                sym = (r.get("symbol") or "").strip().upper()
                if sym:
                    def num(k):
                        try:
                            return float(r[k]) / 100.0
                        except Exception:
                            return None
                    out[sym] = {"gnpa": num("gnpa_pct"), "nnpa": num("nnpa_pct"), "car": num("car_pct"), "nim": num("nim_pct"), "bank_data_as_of": r.get("as_of")}
    except Exception:
        pass
    return out


def fill_meta(rec: dict, name: str | None = None, nse: str | None = None) -> None:
    """Yahoo's info call is often blocked on cloud hosts (sector/name come back empty).  The NSE list always
    has the industry and company name, so fill any gap from it and map it to the sector names the rules use."""
    if nse:
        rec["nse_industry"] = nse
    if not rec.get("sector") or rec["sector"] == "Unknown":
        rec["sector"] = NSE_TO_SECTOR.get(nse or "", nse or "Unknown")
    if not rec.get("industry") or rec["industry"] == "Unknown":
        rec["industry"] = nse or "Unknown"
    if name and (not rec.get("name") or rec["name"] == rec.get("symbol")):
        rec["name"] = name
    if rec.get("sector") in FIN_SECTORS:
        rec["fin_type"] = ("asset_light" if rec.get("symbol") in ASSET_LIGHT_FIN else
                           "insurer" if rec.get("symbol") in INSURERS else "lender")


def fetch_prices(symbols: list[str], downloader=None) -> dict[str, dict]:
    """Latest price, previous close, day change % and bar date from Yahoo (delayed, not tick-by-tick)."""
    if downloader is None:
        from backend.prices import download_history as downloader
    data = downloader([s + ".NS" for s in symbols], period="5d")
    out = {}
    for s in symbols:
        d = data.get(s + ".NS")
        if d is None or len(d) == 0:
            continue
        c = d["Close"].dropna()
        if not len(c):
            continue
        p = float(c.iloc[-1])
        prev = float(c.iloc[-2]) if len(c) > 1 else None
        out[s] = {"price": round(p, 2), "prev_close": round(prev, 2) if prev else None,
                  "change_pct": round((p / prev - 1) * 100, 2) if prev else None, "date": str(c.index[-1].date())}
    return out


def apply_price(rec: dict, q: dict | None) -> None:
    """Attach the live price and fill the price-based valuation inputs that Yahoo's info call did not supply
    (P/E = price / annual diluted EPS, P/B, market cap, EV/EBITDA) from the financial statements."""
    if not q or not q.get("price"):
        return
    p = q["price"]
    rec.update(price=p, day_change_pct=q.get("change_pct"), price_date=q.get("date"))
    sh, eps0, eq0 = rec.get("shares"), rec.get("eps0"), rec.get("equity0")
    if rec.get("pe") is None and eps0 is not None and eps0 > 0:
        rec["pe"] = p / eps0
    if rec.get("mcap_cr") is None and sh:
        rec["mcap_cr"] = p * sh / 1e7
    if rec.get("pb") is None and sh and eq0 and eq0 > 0:
        rec["pb"] = p / (eq0 / sh)
    if rec.get("ev_ebitda") is None and sh and rec.get("ebitda0") and rec["ebitda0"] > 0:
        rec["ev_ebitda"] = (p * sh + (rec.get("debt0") or 0) - (rec.get("cash0") or 0)) / rec["ebitda0"]
    roe = rec.get("roe")
    rec["pb_roe"] = (rec["pb"] / (roe * 100)) if rec.get("pb") and roe and roe > 0 else None
    pe, g = rec.get("pe"), rec.get("eps_growth_pct")
    rec["peg"] = (pe / g) if (pe and pe != 999.0 and g and g > 0) else None


def run_bqfv(universe: str = "nifty250", log=print, cfg: Cfg | None = None, fetcher=fetch_one, price_fetcher=None) -> dict:
    cfg = cfg or Cfg()
    log("Loading universe")
    uni = load_universe(universe)
    syms = uni["symbol"].tolist()
    ind = dict(zip(uni["symbol"], uni["nse_sector"]))
    names = dict(zip(uni["symbol"], uni["name"]))
    log(f"{len(syms)} symbols in universe")
    log("Checking whether Yahoo fundamentals are reachable")
    probe = fetcher("RELIANCE")
    if probe.get("revenue") is None and probe.get("pe") is None and probe.get("roe") is None and probe.get("ebit_margin") is None:
        raise RuntimeError("Yahoo Finance fundamentals are blocked from this server (common on cloud IPs). "
                           "This screener needs statements data, so it cannot run here right now - try again later "
                           "or run locally.")
    recs = fetch_fundamentals(syms, cfg, log=log, fetcher=fetcher)
    recs = {s: dict(r) for s, r in recs.items()}              # work on copies; the cache keeps the raw records
    log("Fetching live prices")
    try:
        live = (price_fetcher or fetch_prices)([s for s, r in recs.items() if not r.get("error")])
    except Exception:
        live = {}
    bank = load_bank_data()
    for s, r in recs.items():
        fill_meta(r, names.get(s), ind.get(s))
        apply_price(r, live.get(s))
        if bank.get(s) and is_lender(r):
            r.update(bank[s])
    ok = {s: r for s, r in recs.items() if not r.get("error")}
    errors = [{"symbol": s, "reason": r["error"]} for s, r in recs.items() if r.get("error")]
    log("Applying eligibility")
    med = sector_medians(ok)

    t1, t2, t3, lookup = [], [], [], {}
    for s, r in ok.items():
        a, b = score_table(r, 1, cfg), score_table(r, 2, cfg)
        v = valuation(r, med, cfg)
        lookup[s] = {**compact(r), "t1": a, "t2": b, "t3": v,
                     "in_t1": a["pass"], "in_t2": a["pass"] and b["pass"], "in_t3": a["pass"] and b["pass"] and v["pass"]}
    log("Scoring")
    for s, d in lookup.items():
        base = {**compact(ok[s]), "nse_industry": ok[s].get("nse_industry")}
        t1.append({**base, "score": d["t1"]["score"], "passed": d["t1"]["passed"], "evaluated": d["t1"]["evaluated"],
                   "need": d["t1"]["need"], "coverage": d["t1"]["coverage"], "pass": d["t1"]["pass"],
                   "failed": d["t1"]["failed"], "rows": d["t1"]["rows"]})
        if d["in_t1"]:
            t2.append({**base, "score": d["t2"]["score"], "passed": d["t2"]["passed"], "evaluated": d["t2"]["evaluated"],
                       "need": d["t2"]["need"], "coverage": d["t2"]["coverage"], "pass": d["t2"]["pass"],
                       "failed": d["t2"]["failed"], "rows": d["t2"]["rows"], "t1_score": d["t1"]["score"]})
        if d["in_t2"]:
            comp = 0.40 * d["t1"]["score"] + 0.35 * d["t2"]["score"] + 0.25 * d["t3"]["score"]
            t3.append({**base, "val_score": d["t3"]["score"], "val_pass": d["t3"]["pass"], "rows": d["t3"]["rows"],
                       "t1_score": d["t1"]["score"], "t2_score": d["t2"]["score"], "composite": round(comp, 1)})
    t1.sort(key=lambda x: (-x["pass"], -x["score"]))
    t2.sort(key=lambda x: (-x["pass"], -x["score"]))
    t3.sort(key=lambda x: (-x["val_pass"], -x["composite"]))
    return {
        "generated_at": pd.Timestamp.now('UTC').isoformat(), "universe": universe, "universe_size": len(syms),
        "scanned": len(ok), "errors": errors, "prices_live": len(live),
        "price_note": "Prices come from Yahoo daily data and can be delayed ~15 min; they update on every run and via the refresh button.",
        "config": {"t1_min_share": cfg.t1_min_share, "t2_min_share": cfg.t2_min_share, "t3_min_score": cfg.t3_min_score,
                   "min_coverage": cfg.min_coverage,
                   "criteria": [{k: c[k] for k in ("key", "label", "table", "formula", "op", "thr", "unit", "w", "fin_skip", "extra")}
                                for c in CRITERIA]},
        "sector_medians": med,
        "counts": {"table1_scanned": len(t1), "table1_passed": sum(1 for x in t1 if x["pass"]),
                   "table2_evaluated": len(t2), "table2_passed": sum(1 for x in t2 if x["pass"]),
                   "table3_valuation_ready": len(t3), "table3_valuation_ok": sum(1 for x in t3 if x["val_pass"])},
        "table1": t1, "table2": t2, "table3": t3, "lookup": lookup,
    }
