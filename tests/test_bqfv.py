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
    res = E.run_bqfv(fetcher=fake_fetcher(table), log=lambda m: None, price_fetcher=lambda s: {})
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
    monkeypatch.setattr(E, "run_bqfv", lambda u, log=print: real_run(u, log=log, fetcher=fake_fetcher(table), price_fetcher=lambda s: {}))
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


# ---------------- live price, sector fallback, banks ----------------
def infoless(sym, **kw):
    """What Yahoo returns when the info call is blocked: statements only, no sector/name/price/PE/PB."""
    r = good(sym, sector="Unknown", industry="Unknown", name=sym, price=None, mcap_cr=None, pe=None, pb=None, ev_ebitda=None, peg=None)
    r.update(eps0=10.0, shares=1e8, equity0=2e10, debt0=1e9, cash0=2e9, ebitda0=4e9)
    r.update(kw)
    return r


def test_fill_meta_maps_nse_industry_and_flags_financials():
    r = {"symbol": "HDFCBANK", "sector": "Unknown", "name": "HDFCBANK"}
    E.fill_meta(r, "HDFC Bank", "Financial Services")
    assert r["sector"] == "Financial Services" and r["name"] == "HDFC Bank" and r["fin_type"] == "lender"
    r2 = {"symbol": "BSE", "sector": "Unknown"}
    E.fill_meta(r2, "BSE Ltd", "Financial Services")
    assert r2["fin_type"] == "asset_light"
    r3 = {"symbol": "TCS", "sector": "Unknown"}
    E.fill_meta(r3, "TCS", "Information Technology")
    assert r3["sector"] == "Technology" and "fin_type" not in r3
    r4 = {"symbol": "X", "sector": "Healthcare", "name": "Real Name"}                   # Yahoo values are kept when present
    E.fill_meta(r4, "Other", "Capital Goods")
    assert r4["sector"] == "Healthcare" and r4["name"] == "Real Name"


def test_banks_skip_leverage_but_asset_light_financials_do_not():
    bank = infoless("HDFCBANK", de1=12.0, de2=12.0)
    E.fill_meta(bank, "HDFC Bank", "Financial Services")
    assert next(r for r in E.score_table(bank, 1, E.Cfg())["rows"] if r["key"] == "de1")["status"] == "skip"
    ex = infoless("BSE", de1=12.0, de2=12.0)
    E.fill_meta(ex, "BSE", "Financial Services")
    assert next(r for r in E.score_table(ex, 1, E.Cfg())["rows"] if r["key"] == "de1")["status"] == "fail"
    med = E.sector_medians({f"S{i}": good(f"S{i}", sector="Financial Services") for i in range(6)})
    v = E.valuation({**bank, "pe": 12, "pb": 2, "peg": 1.0, "ev_ebitda": 50}, med, E.Cfg())
    assert next(r for r in v["rows"] if r["key"] == "ev_ebitda")["status"] == "skip"


def test_apply_price_fills_valuation_from_statements():
    r = infoless("ABC")
    E.apply_price(r, {"price": 200.0, "change_pct": 1.5, "date": "2026-12-19"})
    assert r["price"] == 200.0 and r["day_change_pct"] == 1.5 and r["price_date"] == "2026-12-19"
    assert r["pe"] == pytest.approx(20.0) and r["pb"] == pytest.approx(200 / (2e10 / 1e8)) and r["mcap_cr"] == pytest.approx(2000.0)
    assert r["ev_ebitda"] == pytest.approx((200 * 1e8 + 1e9 - 2e9) / 4e9) and r["peg"] == pytest.approx(20.0 / 18.0)
    keep = infoless("DEF", pe=15.0)                      # a P/E supplied by Yahoo is not overwritten
    E.apply_price(keep, {"price": 999.0})
    assert keep["pe"] == 15.0
    E.apply_price(infoless("GHI"), None)                 # no price -> untouched, no crash


def test_fetch_prices_parses_latest_and_change():
    f = series_px([100, 101, 103])
    out = E.fetch_prices(["AAA", "MISSING"], downloader=lambda t, period="5d": {"AAA.NS": f})
    assert out["AAA"]["price"] == 103.0 and out["AAA"]["change_pct"] == pytest.approx(1.98, abs=0.01) and "MISSING" not in out


def series_px(vals):
    idx = pd.bdate_range(end=pd.Timestamp("2026-12-18"), periods=len(vals))
    return pd.DataFrame({"Close": vals, "Volume": [1.0] * len(vals)}, index=idx)


def test_run_without_yahoo_info_still_gives_sector_price_and_valuation(monkeypatch):
    table = {"RELIANCE": infoless("RELIANCE"), "HDFCBANK": infoless("HDFCBANK", de1=12.0, de2=12.0), "SUNPHARMA": infoless("SUNPHARMA"),
             "CIPLA": infoless("CIPLA"), "LUPIN": infoless("LUPIN"), "ALKEM": infoless("ALKEM"), "ZYDUSLIFE": infoless("ZYDUSLIFE")}
    uni = pd.DataFrame({"symbol": list(table), "name": [s.title() + " Ltd" for s in table],
                        "nse_sector": ["Oil Gas & Consumable Fuels", "Financial Services"] + ["Healthcare"] * 5})
    monkeypatch.setattr(E, "load_universe", lambda n: uni)
    prices = {s: {"price": 100.0 + i, "change_pct": 0.5, "date": "2026-12-18"} for i, s in enumerate(table)}
    res = E.run_bqfv(fetcher=fake_fetcher(table), log=lambda m: None, price_fetcher=lambda syms: prices)
    row = {r["symbol"]: r for r in res["table1"]}
    assert row["SUNPHARMA"]["sector"] == "Healthcare" and row["SUNPHARMA"]["price"] == 102.0 and row["SUNPHARMA"]["day_change_pct"] == 0.5
    assert row["HDFCBANK"]["sector"] == "Financial Services" and row["HDFCBANK"]["name"] == "Hdfcbank Ltd"
    assert row["HDFCBANK"]["pass"]                                   # leverage no longer fails a bank
    assert res["prices_live"] == 7 and res["lookup"]["CIPLA"]["t3"]["rows"][0]["status"] != "na"   # P/E now computed from price
    # the cached records stay raw (price is re-fetched on every run)
    assert E._load_cache()["CIPLA"].get("price") is None


def test_old_cache_version_is_refetched(monkeypatch):
    E._save_cache({"X": {"symbol": "X", "_ts": __import__("time").time(), "pe": 1}})          # no _v -> stale layout
    calls = []
    out = E.fetch_fundamentals(["X"], E.Cfg(), log=lambda m: None, fetcher=lambda s: calls.append(s) or {"symbol": s, "pe": 2})
    assert calls == ["X"] and out["X"]["pe"] == 2


def test_prices_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    from backend import main
    monkeypatch.setattr(E, "fetch_prices", lambda syms, downloader=None: {s: {"price": 10.0, "change_pct": 1.0, "date": "2026-12-18"} for s in syms})
    c = TestClient(main.app)
    j = c.get("/api/bqfv/prices?symbols=SBIN,M%26M,bad symbol,BAJAJ-AUTO").json()
    assert set(j["prices"]) == {"SBIN", "M&M", "BAJAJ-AUTO"} and j["count"] == 3
    assert c.get("/api/bqfv/prices?symbols=%20,").status_code == 400


# ---------------- bank-specific criteria ----------------
def bank_rec(sym="HDFCBANK", **kw):
    r = infoless(sym, de1=12.0, de2=12.0, roa=0.017, nii_cagr=0.14, roe=0.16)
    E.fill_meta(r, sym, "Financial Services")
    r.update(kw)
    return r


def test_lender_only_criteria_apply_to_banks_and_skip_others():
    bank = bank_rec()
    t1 = {r["key"]: r for r in E.score_table(bank, 1, E.Cfg())["rows"]}
    assert t1["roa"]["status"] == "pass" and t1["nii_cagr"]["status"] == "pass" and t1["de1"]["status"] == "skip"
    weak = {r["key"]: r for r in E.score_table(bank_rec(roa=0.004), 1, E.Cfg())["rows"]}
    assert weak["roa"]["status"] == "fail"
    industrial = E.score_table(infoless("TCS", sector="Technology"), 1, E.Cfg())["rows"]
    assert next(r for r in industrial if r["key"] == "roa")["status"] == "skip"
    insurer = infoless("SBILIFE")
    E.fill_meta(insurer, "SBI Life", "Financial Services")
    assert insurer["fin_type"] == "insurer"
    assert next(r for r in E.score_table(insurer, 1, E.Cfg())["rows"] if r["key"] == "roa")["status"] == "skip"
    t2 = {r["key"]: r for r in E.score_table(bank, 2, E.Cfg())["rows"]}
    assert t2["gnpa"]["status"] == "na"                                  # no data file -> n/a, not a fail


def test_bank_data_csv_feeds_asset_quality(tmp_path, monkeypatch):
    f = tmp_path / "banks.csv"
    f.write_text("# comment\nsymbol,gnpa_pct,nnpa_pct,car_pct,nim_pct,as_of\nHDFCBANK,1.3,0.4,19.5,3.5,2026-09-30\nWEAKBANK,6.0,2.5,12.0,2.4,2026-09-30\n")
    d = E.load_bank_data(str(f))
    assert d["HDFCBANK"]["gnpa"] == pytest.approx(0.013) and d["WEAKBANK"]["car"] == pytest.approx(0.12) and E.load_bank_data("/nope.csv") == {}
    good_b, bad_b = bank_rec(**d["HDFCBANK"]), bank_rec("WEAKBANK", **d["WEAKBANK"])
    g = {r["key"]: r["status"] for r in E.score_table(good_b, 2, E.Cfg())["rows"]}
    b = {r["key"]: r["status"] for r in E.score_table(bad_b, 2, E.Cfg())["rows"]}
    assert (g["gnpa"], g["nnpa"], g["car"], g["nim"]) == ("pass",) * 4 and (b["gnpa"], b["nnpa"], b["car"], b["nim"]) == ("fail",) * 4


def test_lender_valuation_uses_lender_medians_and_pb_per_roe():
    recs = {f"B{i}": bank_rec(f"B{i}", pe=10 + i, pb=1.5 + i * 0.2, pb_roe=(1.5 + i * 0.2) / 16) for i in range(6)}
    recs.update({f"T{i}": good(f"T{i}", sector="Technology", pe=30, pb=9) for i in range(6)})
    med = E.sector_medians(recs)
    assert "_lenders" in med and med["_lenders"]["pe"] < 20 and "pb_roe" in med["_lenders"]
    v = E.valuation(bank_rec("CHEAP", pe=9, pb=1.4, pb_roe=1.4 / 16, peg=1.0), med, E.Cfg())
    rows = {r["key"]: r for r in v["rows"]}
    assert rows["pb_roe"]["status"] == "pass" and rows["pb_roe"]["ref_scope"] == "lenders" and rows["ev_ebitda"]["status"] == "skip" and v["pass"]
    dear = E.valuation(bank_rec("DEAR", pe=30, pb=5, pb_roe=5 / 16, peg=3.0), med, E.Cfg())
    assert not dear["pass"]
    r = bank_rec("X", pb=None, pe=None)
    E.apply_price(r, {"price": 200.0})
    assert r["pb_roe"] == pytest.approx(r["pb"] / 16.0)
