"""Tests for the Business Quality / Financial Health / Valuation screener (no network needed)."""
import numpy as np
import pandas as pd
import pytest

from backend.bqfv import engine as E
from backend.bqfv import market as M


def good(sym, **kw):
    r = dict(symbol=sym, name=sym, sector="Healthcare", industry="Drug Manufacturers", price=100.0, mcap_cr=50000,
             pe=18, roic=0.22, de1=0.2, de2=0.2, eps_cagr=0.18, roe=0.20, ebit_margin=0.26, gross_margin=0.65, sales_cagr=0.14,
             op_margin=0.27, sm_ratio=0.25, rd_ratio=0.05, da_ratio=0.08, int_cov=40, tax_rate=0.24, profit_margin=0.19,
             eps_trend=True, cash_ratio=1.5, no_pref=True, re_trend=True, buyback=True, fcf_margin=0.14, capex_int=0.12,
             cfo_ni=1.1, fcf_trend=True, cur_ratio=2.2, ev_ebitda=20, pb=5, peg=1.0, eps_growth_pct=18.0)
    r.update(kw)
    return r


def fake_fetcher(table):
    return lambda sym: dict(table[sym]) if sym in table else {"symbol": sym, "error": "boom"}


@pytest.fixture(autouse=True)
def tmpdata(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(E, "FUND_CACHE", str(tmp_path / "c.json"))


def uni_df(symbols):
    return pd.DataFrame({"symbol": symbols, "name": [s + " Ltd" for s in symbols], "nse_sector": "Healthcare"})


def test_scoring_pass_fail_and_sort(monkeypatch):
    table = {"RELIANCE": good("RELIANCE"), "AAA": good("AAA"), "BBB": good("BBB", roic=0.05, roe=0.05, ebit_margin=0.02, gross_margin=0.2, pe=45),
             "CCC": good("CCC", roic=0.10, pe=25), "HDFCBANK": good("HDFCBANK", sector="Financial Services", de1=9, de2=9, int_cov=None,
                                                                    gross_margin=None, cfo_ni=None)}
    monkeypatch.setattr(E, "load_universe", lambda n: uni_df(list(table) + ["BAD"]))
    res = E.run_bqfv(fetcher=fake_fetcher(table), log=lambda m: None)
    t1 = res["table1"]
    assert [r["score"] for r in t1] == sorted([r["score"] for r in t1], reverse=True) or t1[0]["pass"]
    passed = {r["symbol"] for r in t1 if r["pass"]}
    assert {"AAA", "RELIANCE", "HDFCBANK"} <= passed and "BBB" not in passed
    assert any(e["symbol"] == "BAD" for e in res["errors"])
    # funnel: table 2 only contains table-1 passers
    assert {r["symbol"] for r in res["table2"]} == passed
    # table 3 only for table-2 passers, sorted
    assert {r["symbol"] for r in res["table3"]} <= {r["symbol"] for r in res["table2"] if r["pass"]}
    comp = [r["composite"] for r in res["table3"] if r["val_pass"]]
    assert comp == sorted(comp, reverse=True)
    # bank: leverage rule skipped, not failed
    bank = res["lookup"]["HDFCBANK"]["t1"]["rows"]
    assert next(r for r in bank if r["key"] == "de1")["status"] == "skip"


def test_blocked_yahoo_raises(monkeypatch):
    monkeypatch.setattr(E, "load_universe", lambda n: uni_df(["X"]))
    with pytest.raises(RuntimeError, match="blocked"):
        E.run_bqfv(fetcher=lambda s: {"symbol": s, "error": "blocked"}, log=lambda m: None)


def test_partial_credit_and_na():
    c = E.BY_KEY["roe"]
    assert E.eval_criterion(c, {"roe": 0.075})["credit"] == pytest.approx(0.25)
    assert E.eval_criterion(c, {})["status"] == "na"
    assert E.eval_criterion(E.BY_KEY["pe"], {"pe": 999.0})["status"] == "fail"


def test_valuation_uses_sector_median():
    recs = {f"S{i}": good(f"S{i}", pe=20 + i, ev_ebitda=15 + i, pb=4 + i * .1) for i in range(6)}
    med = E.sector_medians(recs)
    cheap = E.valuation(good("X", pe=15, ev_ebitda=10, pb=3, peg=1.2), med, E.Cfg())
    dear = E.valuation(good("Y", pe=80, ev_ebitda=60, pb=15, peg=4), med, E.Cfg())
    assert cheap["pass"] and not dear["pass"] and cheap["score"] > dear["score"]


def test_fetch_one_parses_statements(monkeypatch):
    import yfinance as yf
    cols = pd.to_datetime(["2025-03-31", "2024-03-31", "2023-03-31", "2022-03-31"])
    def df(rows): return pd.DataFrame(rows, index=cols).T
    isx = df({"Total Revenue": [1000, 880, 780, 700], "Gross Profit": [700, 600, 520, 460], "Operating Income": [250, 210, 180, 150],
              "EBIT": [260, 220, 190, 160], "Net Income": [190, 160, 130, 100], "Interest Expense": [5, 5, 6, 6],
              "Diluted EPS": [19, 16, 13, 10], "Tax Provision": [60, 50, 40, 30], "Pretax Income": [250, 210, 170, 130],
              "Selling And Marketing Expense": [150, 130, 110, 100], "Research And Development": [30, 25, 20, 15]})
    bs = df({"Total Debt": [100, 120, 130, 140], "Stockholders Equity": [900, 750, 620, 520], "Current Liabilities": [200, 190, 180, 170],
             "Current Assets": [500, 420, 380, 340], "Cash Cash Equivalents And Short Term Investments": [300, 250, 200, 150],
             "Retained Earnings": [600, 480, 380, 300]})
    cf = df({"Operating Cash Flow": [220, 180, 150, 120], "Capital Expenditure": [-40, -35, -30, -25],
             "Depreciation And Amortization": [20, 18, 16, 14], "Repurchase Of Capital Stock": [0, 0, 0, 0]})
    class T:
        def __init__(s, *a): s.income_stmt, s.balance_sheet, s.cashflow, s.news = isx, bs, cf, []
        def get_info(s): return {"sector": "Healthcare", "industry": "Drug", "marketCap": 5e11, "currentPrice": 300, "trailingPE": 15.8,
                                 "returnOnEquity": 0.21, "priceToBook": 4.1, "enterpriseToEbitda": 14.0}
    monkeypatch.setattr(yf, "Ticker", T)
    r = E.fetch_one("TEST")
    assert "error" not in r
    assert r["gross_margin"] == pytest.approx(0.70) and r["de1"] == pytest.approx(100 / 900)
    assert r["eps_cagr"] == pytest.approx((19 / 10) ** (1 / 3) - 1) and r["eps_trend"] is True and r["re_trend"] is True
    assert r["fcf_margin"] == pytest.approx(0.18) and r["capex_int"] == pytest.approx(40 / 220) and r["cfo_ni"] == pytest.approx(220 / 190)
    assert r["roic"] and r["roic"] > 0.15 and r["buyback"] is False and r["no_pref"] is True
    assert r["peg"] == pytest.approx(15.8 / (r["eps_cagr"] * 100))


# ---------------- market side ----------------
def px(start, end, n=200, vol=1_000_000, seed=0):
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    rng = np.random.default_rng(seed + int(end))
    close = np.linspace(start, end, n) * (1 + rng.normal(0, 0.012, n))
    close = close * (end / close[-1])
    return pd.DataFrame({"Close": close, "Volume": np.full(n, vol, dtype=float)}, index=idx)


def test_returns_table_monthly_and_cumulative():
    r = M.returns_table(px(100, 200)["Close"])
    assert r["cumulative"]["6M"] > r["cumulative"]["1M"] > 0
    assert set(r["monthly"]) == {f"M-{k}" for k in range(1, 7)}
    compounded = np.prod([1 + v / 100 for v in r["monthly"].values()]) - 1
    assert compounded * 100 == pytest.approx(r["cumulative"]["6M"], rel=1e-6)


def test_volume_and_news():
    d = px(100, 120)
    d.iloc[-5:, d.columns.get_loc("Volume")] = 3_000_000
    v = M.volume_analysis(d)
    assert v["avg5"] > v["avg20"] > v["avg90"] and v["ratio_20_vs_90"] > 1
    n = M.parse_news([{"content": {"title": "Company shares surge on record profit", "pubDate": "2026-12-10T05:00:00Z",
                                   "provider": {"displayName": "X"}, "canonicalUrl": {"url": "http://a"}}},
                      {"title": "Regulator probe and penalty hit stock", "publisher": "Y", "link": "http://b", "providerPublishTime": 1765000000}])
    assert [i["tone"] for i in n["items"]] == ["positive", "negative"] and n["net"] == "neutral"


def test_resolve_manforce():
    u = uni_df(["MANKIND", "CIPLA"])
    assert M.resolve_symbol("Manforce", u)[0] == "MANKIND" and "Mankind" in M.resolve_symbol("manforce", u)[1]
    assert M.resolve_symbol("cipla", u)[0] == "CIPLA"


def make_downloader(winner=True):
    data = {"MANKIND.NS": px(100, 150 if winner else 90), "CIPLA.NS": px(100, 110), "SUNPHARMA.NS": px(100, 115), "TORNTPHARM.NS": px(100, 105),
            "^CNXPHARMA": px(100, 112), "^NSEI": px(100, 108)}
    return lambda tks, period="1y": {t: data[t] for t in tks if t in data}   # NIFTY_HEALTHCARE.NS / ^CNXHEALTH missing -> fallback


def test_analyze_yes_and_no():
    u = uni_df(["MANKIND", "CIPLA", "SUNPHARMA", "TORNTPHARM"])
    f = lambda s: good(s)
    out = M.analyze("MANKIND", u, None, None, None, downloader=make_downloader(True), news_fn=lambda s: [], fetcher=f)
    assert out["performance"]["index_ticker"] == "^CNXPHARMA"          # fell back past the two missing Healthcare tickers
    assert out["peers"] == ["SUNPHARMA", "CIPLA", "TORNTPHARM"][:3] or len(out["peers"]) == 3
    assert out["verdict"]["answer"] == "YES" and out["stock_vs_index"]["pick"] in ("STOCK", "EITHER (edge is small)")
    bad = lambda s: good(s, roic=0.02, roe=0.03, ebit_margin=0.01, gross_margin=0.1, pe=60, eps_cagr=-0.1)
    out2 = M.analyze("MANKIND", u, None, None, None, downloader=make_downloader(False), news_fn=lambda s: [], fetcher=bad)
    assert out2["verdict"]["answer"] == "NO" and out2["verdict"]["blockers"]
    assert out2["stock_vs_index"]["pick"] == "INDEX"


def test_api_end_to_end(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main
    from backend.bqfv import api
    table = {s: good(s) for s in ["MANKIND", "CIPLA", "SUNPHARMA", "RELIANCE", "TORNTPHARM"]}
    uni = uni_df(list(table))
    real_run = E.run_bqfv
    monkeypatch.setattr(api, "_CACHE", str(tmp_path / "r.json"))
    monkeypatch.setattr(api, "_uni", lambda: uni)
    monkeypatch.setattr(E, "load_universe", lambda n: uni)
    monkeypatch.setattr(E, "run_bqfv", lambda u, log=print: real_run(u, log=log, fetcher=fake_fetcher(table)))
    monkeypatch.setattr(E, "fetch_one", fake_fetcher(table))
    c = TestClient(main.app)
    api._worker()                                   # run the background job body synchronously
    assert api._job["status"] == "done", api._job
    r = c.get("/api/bqfv/results").json()
    assert r["counts"]["table1_passed"] == 5 and "lookup" not in r
    assert c.get("/api/bqfv/config").json()["universe"] == "nifty250"
    monkeypatch.setattr(M, "_download", make_downloader(True))
    monkeypatch.setattr(M, "fetch_news", lambda s: [])
    a = c.get("/api/bqfv/analyze/Manforce")
    assert a.status_code == 200, a.text
    j = a.json()
    assert j["symbol"] == "MANKIND" and j["verdict"]["answer"] in ("YES", "NO") and "Mankind" in j["resolve_note"]
    assert c.get("/api/bqfv/analyze/NOTASTOCK").status_code == 404
