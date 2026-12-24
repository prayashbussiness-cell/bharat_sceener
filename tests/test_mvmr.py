"""Tests for Momentum_vs_MeanReversion_Filter (no network)."""
import numpy as np
import pandas as pd
import pytest

from backend import prices
from backend.mvmr import engine as E


@pytest.fixture(autouse=True)
def tmpdata(tmp_path, monkeypatch):
    from backend import store
    monkeypatch.setattr(E, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MVMR_EXTRAS", "0")                 # no network calls (calendar/news/delivery) in unit tests
    for k in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST", "ALERT_EMAIL_TO"):
        monkeypatch.delenv(k, raising=False)


N = 800
IDX = pd.bdate_range(end=pd.Timestamp("2026-12-18"), periods=N)


def series(fn, vol=2_000_000, seed=0, noise=0.006):
    rng = np.random.default_rng(seed)
    t = np.arange(N)
    base = fn(t)
    close = base * (1 + rng.normal(0, noise, N))
    v = np.full(N, float(vol))
    return pd.DataFrame({"Close": close, "Volume": v}, index=IDX)


def flat(level=100.0): return lambda t: np.full(len(t), level)


def make_universe(frames):
    df = pd.DataFrame({"symbol": list(frames), "name": [s + " Ltd" for s in frames], "nse_sector": "Industrials"})
    return df, {s + ".NS": f for s, f in frames.items()}


def test_frame_for_handles_all_yfinance_layouts():
    f = series(flat())
    one_multi = pd.concat({"^NSEI": f}, axis=1)               # single ticker WITH MultiIndex (the bug)
    flat_cols = f.copy()                                       # older yfinance, single ticker, flat
    two = pd.concat({"A.NS": f, "B.NS": f}, axis=1)
    swapped = pd.concat({"A.NS": f}, axis=1).swaplevel(axis=1)
    assert prices.frame_for(one_multi, "^NSEI") is not None
    assert prices.frame_for(flat_cols, "^NSEI") is not None
    assert prices.frame_for(two, "B.NS") is not None and prices.frame_for(two, "C.NS") is None
    assert prices.frame_for(swapped, "A.NS") is not None
    assert prices.frame_for(pd.DataFrame(), "X") is None


def test_download_history_retries_missing_and_single_ticker():
    f = series(flat())
    calls = []
    def raw(tickers, period):
        calls.append(list(tickers))
        if len(tickers) > 2:
            return pd.concat({t: f for t in tickers if t != "BAD.NS"}, axis=1)     # BAD missing in the big chunk
        return pd.concat({t: f for t in tickers}, axis=1)
    out = prices.download_history(["A.NS", "B.NS", "C.NS", "BAD.NS"], chunk=4, raw=raw)
    assert set(out) == {"A.NS", "B.NS", "C.NS", "BAD.NS"} and len(calls) == 2


def test_horizon_returns_known_values():
    close = pd.Series(np.linspace(100, 400, N), index=IDX)
    hr = E.horizon_returns(close)
    assert hr["cum"]["1M"] > 0 and hr["cum"]["3Y"] > hr["cum"]["1Y"] > hr["cum"]["6M"]
    prod = np.prod([1 + v / 100 for v in hr["monthly"].values()]) - 1
    assert prod * 100 == pytest.approx(hr["cum"]["6M"], rel=1e-6)
    short = E.horizon_returns(close.iloc[-300:])                 # < 2 years of data -> 2Y/3Y unavailable
    assert short["cum"]["1Y"] is not None and short["cum"]["2Y"] is None and short["cum"]["3Y"] is None


def test_rsi_extremes():
    up = pd.Series(np.linspace(100, 200, 60)); dn = pd.Series(np.linspace(200, 100, 60))
    assert E.rsi_wilder(up).iloc[-1] == 100 and E.rsi_wilder(dn).iloc[-1] < 1


def momentum_frames():
    fr = {}
    # A: strong climb across months 2-12, drop in the last month -> must still rank near the top
    fr["WIN_DIP"] = series(lambda t: np.where(t < N - 252, 100, 100 * (1 + 1.2 * np.clip((t - (N - 252)) / 231, 0, 1))) *
                           np.where(t >= N - 21, 0.88, 1))
    # B: flat for 11 months then explodes only in the final month -> skip-month must exclude that jump
    fr["LAST_MONTH_ONLY"] = series(lambda t: np.where(t < N - 21, 100, 100 + (t - (N - 21)) * 4.0))
    for i in range(30):
        fr[f"S{i:02d}"] = series(lambda t, i=i: 100 * (1 + (i - 15) / 100 * np.clip((t - (N - 260)) / 260, 0, 1)), seed=i + 1)
    return fr


def test_momentum_ranking_and_skip_month():
    uni, px = make_universe(momentum_frames())
    stocks = {s: {"close": px[s + ".NS"]["Close"], "volume": px[s + ".NS"]["Volume"], "turnover_cr": 10.0} for s in uni["symbol"]}
    cfg = E.Cfg()
    mom = E.build_momentum(stocks, cfg)
    syms = [r["symbol"] for r in mom["rows"]]
    assert len(syms) == 25 and syms[0] == "WIN_DIP"
    assert "LAST_MONTH_ONLY" not in syms[:5]                      # its jump sits inside the skipped month
    sig = [r["signal_12_1"] for r in mom["rows"]]
    assert sig == sorted(sig, reverse=True)
    assert mom["bucket_n"] == 10 and mom["rows"][0]["in_top_bucket"] and not mom["rows"][-1]["in_top_bucket"]
    # liquidity filter removes stocks below the threshold
    stocks["WIN_DIP"]["turnover_cr"] = 1.0
    assert "WIN_DIP" not in [r["symbol"] for r in E.build_momentum(stocks, cfg)["rows"]]


def test_momentum_new_hold_exit_state():
    rows = [{"symbol": s} for s in ["A", "B", "C"]]
    st, ex, first = E.momentum_status(rows, "2026-11-30", {})
    assert first and st["month"] == "2026-11" and rows[0]["status"] == "—"
    rows2 = [{"symbol": s} for s in ["B", "C", "D"]]
    st2, ex2, first2 = E.momentum_status(rows2, "2026-12-18", st)
    assert not first2 and ex2 == ["A"] and [r["status"] for r in rows2] == ["HOLD", "HOLD", "NEW"]
    rows3 = [{"symbol": s} for s in ["B", "C", "E"]]                  # same month re-run keeps comparing to LAST month
    st3, ex3, _ = E.momentum_status(rows3, "2026-12-19", st2)
    assert [r["status"] for r in rows3] == ["HOLD", "HOLD", "NEW"] and ex3 == ["A"]


def meanrev_frames():
    fr = {}
    fr["OVERSOLD"] = series(lambda t: np.where(t < N - 4, 100, 100 * (1 - 0.05 * (t - (N - 5)))), noise=0.002, seed=11)   # -5% a day for 4 days, no single-day gap
    gap = series(flat(100), noise=0.002, seed=12)
    gap.iloc[-6:, gap.columns.get_loc("Close")] *= 0.88                          # -12% gap down...
    gap.iloc[-6, gap.columns.get_loc("Volume")] = 12_000_000                      # ...on 6x volume
    fr["NEWS_GAP"] = gap
    for i in range(30):
        fr[f"N{i:02d}"] = series(flat(100 + i), noise=0.01, seed=20 + i)
    return fr


def test_meanrev_signals_news_gap_and_exits():
    uni, px = make_universe(meanrev_frames())
    stocks = {s: {"close": px[s + ".NS"]["Close"], "volume": px[s + ".NS"]["Volume"], "turnover_cr": 10.0} for s in uni["symbol"]}
    cfg = E.Cfg()
    mr = E.build_meanrev(stocks, cfg, IDX[-1])
    rows = {r["symbol"]: r for r in mr["rows"]}
    assert "NEWS_GAP" in mr["excluded_gap"] and "NEWS_GAP" not in rows
    top = mr["rows"][0]
    assert top["symbol"] == "OVERSOLD" and top["full_signal"] and top["rsi14"] <= 30 and top["z20"] <= -2
    assert top["target_price"] > stocks["OVERSOLD"]["close"].iloc[-1] and top["stop_price"] < stocks["OVERSOLD"]["close"].iloc[-1]
    keys = [(r["full_signal"], r["signals_met"], r["score"]) for r in mr["rows"]]
    assert len(mr["rows"]) == 20 and keys == sorted(keys, reverse=True)
    assert mr["rows"][0]["time_stop"] > str(IDX[-1].date())


def test_regime_states():
    cfg = E.Cfg()
    calm = pd.Series(np.linspace(100, 200, 900) * (1 + np.random.default_rng(1).normal(0, 0.004, 900)), index=IDX[-900:] if len(IDX) >= 900 else pd.bdate_range(end="2026-12-18", periods=900))
    assert E.regime(calm, 15.0, cfg)["state"] in ("GREEN", "AMBER")
    assert E.regime(None, None, cfg)["state"] == "UNKNOWN"
    rng = np.random.default_rng(2)
    r = np.concatenate([rng.normal(0.0004, 0.006, 780), rng.normal(-0.004, 0.02, 90), rng.normal(0.006, 0.02, 21)])
    crash = pd.Series(100 * np.cumprod(1 + r), index=pd.bdate_range(end="2026-12-18", periods=len(r)))
    out = E.regime(crash, 30.0, cfg)
    assert out["state"] in ("RED", "AMBER") and out["suggested_exposure"] == pytest.approx(0.4, abs=0.01)


def test_run_filter_and_api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main
    from backend.mvmr import api
    frames = {**momentum_frames(), **{k: v for k, v in meanrev_frames().items() if k not in momentum_frames()}}
    uni, px = make_universe(frames)
    monkeypatch.setattr(E, "load_universe", lambda n: uni)
    dl = lambda tick, period="4y", log=None, **k: {t: px[t] for t in tick if t in px}
    idx = lambda t: {t: series(lambda x: 100 + x * 0.1, seed=5)} if t == "^NSEI" else {}
    real = E.run_filter
    monkeypatch.setattr(E, "run_filter", lambda u, log=print, cfg=None: real(u, log=log, cfg=cfg, downloader=dl, index_downloader=idx))
    c = TestClient(main.app)
    api._worker()
    assert api._job["status"] == "done", api._job
    r = c.get("/api/mvmr/results").json()
    assert len(r["momentum"]["rows"]) == 25 and len(r["meanrev"]["rows"]) == 20
    row = r["momentum"]["rows"][0]
    assert set(row["returns"]) == {"1M", "2M", "3M", "4M", "5M", "6M", "1Y", "2Y", "3Y"} and row["price"] > 0
    assert set(r["meanrev"]["rows"][0]["returns"]) == set(row["returns"]) and r["regime"]["index_used"] == "^NSEI"
    assert r["momentum"]["first_run"] is True
    assert c.get("/api/mvmr/config").json()["name"] == "Momentum_vs_MeanReversion_Filter"
    api._worker()                                                    # second run in the same month: statuses vs previous list
    r2 = c.get("/api/mvmr/results").json()
    assert r2["momentum"]["first_run"] is True                      # nothing from a prior month yet
