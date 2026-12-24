"""Tests for the extended filter: caps, quality gate, confirmation, regime inputs, extras, store, alerts, backtest, scorecard."""
import json
import pickle
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from backend import alerts, store
from backend.mvmr import backtest as BT
from backend.mvmr import engine as E
from backend.mvmr import extras as X
from backend.mvmr import scorecard as SC
from tests.test_mvmr import IDX, N, flat, make_universe, meanrev_frames, momentum_frames, series


@pytest.fixture(autouse=True)
def tmpdata(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MVMR_EXTRAS", "0")
    for k in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY", "SUPABASE_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST", "ALERT_EMAIL_TO"):
        monkeypatch.delenv(k, raising=False)


def stocks_from(frames, sector="A"):
    uni, px = make_universe(frames)
    out = {}
    for s in uni["symbol"]:
        f = px[s + ".NS"]
        out[s] = {"close": f["Close"], "volume": f["Volume"], "turnover_cr": 10.0, "sector": sector if not callable(sector) else sector(s)}
    return out


# ---------------- momentum: sector cap, quality gate, extra strength fields ----------------
def test_momentum_sector_cap_and_quality_gate_and_strength_fields():
    st = stocks_from(momentum_frames(), sector=lambda s: "Pharma" if s in ("WIN_DIP", "S29", "S28", "S27", "S26", "S25") else s)                       # every other stock is its own sector
    cfg = E.Cfg()
    plain = E.build_momentum(st, cfg)
    assert sum(1 for r in plain["rows"] if st[r["symbol"]]["sector"] == "Pharma") >= 5
    cfg.sector_cap = 2
    capped = E.build_momentum(st, cfg)
    assert sum(1 for r in capped["rows"] if st[r["symbol"]]["sector"] == "Pharma") == 2 and len(capped["rows"]) == 25
    assert capped["skipped_cap"] and capped["sector_counts"]["Pharma"] == 2
    cfg2 = E.Cfg()
    q = {s: {"in_t1": True, "in_t2": s.endswith(("0", "1", "2", "3", "4"))} for s in st}
    gated = E.build_momentum(st, E.Cfg(), q)
    assert {r["quality"] for r in gated["rows"]} <= {"Pass T1+T2", "Pass T1 only"}
    cfg2.quality_gate = True
    g2 = E.build_momentum(st, cfg2, q)
    assert g2["rows"] and all(r["quality"] == "Pass T1+T2" for r in g2["rows"]) and g2["skipped_quality"] > 0
    top = plain["rows"][0]
    assert top["pos_months"] >= 9 and top["months_n"] == 12 and top["ret_per_vol"] and top["below_52w_high"] <= 0


# ---------------- mean reversion: confirmation + %B ----------------
def test_meanrev_confirmation_and_pctb():
    fr = meanrev_frames()
    bounce = series(lambda t: np.where(t < N - 5, 100, 100 * (1 - 0.05 * (t - (N - 6)))), noise=0.002, seed=33)
    bounce.iloc[-1, bounce.columns.get_loc("Close")] = float(bounce["Close"].iloc[-2]) * 1.04       # last day bounces
    bounce["High"] = bounce["Close"] * 1.01
    bounce.iloc[-2, bounce.columns.get_loc("High")] = float(bounce["Close"].iloc[-2]) * 1.005
    fr["BOUNCE"] = bounce
    st = stocks_from(fr)
    st["BOUNCE"]["high"] = bounce["High"]
    cfg = E.Cfg()
    mr = E.build_meanrev(st, cfg, IDX[-1])
    rows = {r["symbol"]: r for r in mr["rows"]}
    assert rows["OVERSOLD"]["confirmed"] is False and rows["BOUNCE"]["confirmed"] is True
    assert rows["OVERSOLD"]["pctb"] is not None and rows["OVERSOLD"]["pctb"] < 0.1
    cfg.confirm_only = True
    only = E.build_meanrev(st, cfg, IDX[-1])
    assert all(r["confirmed"] for r in only["rows"]) and only["skipped_unconfirmed"] > 0 and "OVERSOLD" not in [r["symbol"] for r in only["rows"]]
    assert rows["OVERSOLD"]["rr_ratio"] and rows["OVERSOLD"]["rr_ratio"] > 0


# ---------------- regime: breadth + VIX ----------------
def calm_index():
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 1, 900) * np.linspace(0.008, 0.002, 900)            # volatility falling over time -> calm now
    return pd.Series(np.linspace(100, 200, 900) * (1 + noise), index=pd.bdate_range(end="2026-12-18", periods=900))


def test_regime_uses_breadth_and_vix():
    cfg = E.Cfg()
    base = E.regime(calm_index(), 15.0, cfg)
    assert base["state"] == "GREEN"
    narrow = E.regime(calm_index(), 15.0, cfg, breadth={"above_200_pct": 22.0}, vix=14.0)
    assert narrow["state"] == "AMBER" and "weak breadth" in narrow["reasons"]
    fear = E.regime(calm_index(), 15.0, cfg, breadth={"above_200_pct": 70.0}, vix=26.0)
    assert fear["state"] == "AMBER" and "high India VIX" in fear["reasons"] and fear["vix"] == 26.0
    fine = E.regime(calm_index(), 15.0, cfg, breadth={"above_200_pct": 70.0}, vix=13.0)
    assert fine["state"] == "GREEN"
    st = stocks_from(momentum_frames())
    b = E.compute_breadth(st)
    assert 0 <= b["above_200_pct"] <= 100 and b["n"] == len(st)


def test_risk_flags():
    tech = {"gaps": [{"ret_pct": -9.1, "vol_x": 4.2, "sessions_ago": 3}], "rsi": {"value": 83}, "atr": {"pct": 5.6}}
    fl = E.risk_flags(tech, {"results_in_days": 2, "neg_news": 2})
    kinds = {f["kind"]: f for f in fl}
    assert set(kinds) == {"results", "news", "gap", "rsi", "vol"} and kinds["results"]["sev"] == "high" and kinds["news"]["sev"] == "high"
    assert E.risk_flags({"gaps": []}, {"results_in_days": 30, "neg_news": 0}) == []


# ---------------- full run: technical columns, extras, alerts, signal log ----------------
def run_full(monkeypatch, **kw):
    frames = {**momentum_frames(), **{k: v for k, v in meanrev_frames().items() if k not in momentum_frames()}}
    uni, px = make_universe(frames)
    monkeypatch.setattr(E, "load_universe", lambda n: uni)
    dl = lambda tick, period="4y", log=None, **k: {t: px[t] for t in tick if t in px}
    idx = lambda t: {t: series(lambda x: 100 + x * 0.1, seed=5)} if t == "^NSEI" else ({t: series(flat(15.0), seed=6)} if t == "^INDIAVIX" else {})
    return E.run_filter("nifty250", log=lambda m: None, downloader=dl, index_downloader=idx, **kw)


def test_run_has_technicals_strength_and_planner(monkeypatch):
    res = run_full(monkeypatch)
    r = res["momentum"]["rows"][0]
    assert r["tech"]["supertrend"]["dir"] in ("green", "red") and r["tech"]["rsi"]["value"] is not None
    assert r["tech"]["macd"]["color"] in ("green", "red") and r["tech"]["ema_w50"]["gap_pct"] is not None
    assert r["plan"]["atr_stop"] < r["price"] and r["plan"]["risk_per_share_atr"] > 0
    assert r["sector_rank"] and r["rs_6m_nifty"] is not None and isinstance(r["risk_flags"], list)
    mr = res["meanrev"]["rows"][0]
    assert mr["plan"]["risk_per_share_stop"] > 0 and mr["rr_ratio"]
    assert res["regime"]["vix"] == pytest.approx(15.0, abs=0.5) and res["regime"]["breadth"]["n"] > 30 and res["sectors"]
    assert res["data_health"]["stale_n"] == 0 and res["storage"].startswith("local")


def test_extras_delivery_and_events_flow_into_rows(monkeypatch):
    csv = "SYMBOL, SERIES, DELIV_PER\nWIN_DIP, EQ, 61.5\nOVERSOLD, EQ, 48.0\nS01, BE, 99\n"
    monkeypatch.setenv("MVMR_EXTRAS", "1")
    res = run_full(monkeypatch, delivery_getter=lambda url: csv if "18122026" in url or "17122026" in url else None,
                   extras_fns=(lambda s, today: 3 if s == "WIN_DIP" else None, lambda s, today: (2, 4) if s == "WIN_DIP" else (0, 3)))
    w = next(r for r in res["momentum"]["rows"] if r["symbol"] == "WIN_DIP")
    assert w["delivery"]["today"] == 61.5 and w["events"]["results_in_days"] == 3
    kinds = {f["kind"] for f in w["risk_flags"]}
    assert {"results", "news"} <= kinds
    assert res["extras_status"] == {"delivery": True, "events_news": True}


def test_fetch_delivery_averages_recent_sessions():
    day1 = "SYMBOL, SERIES, DELIV_PER\nABC, EQ, 60\nXYZ, EQ, 30\n"
    day2 = "SYMBOL, SERIES, DELIV_PER\nABC, EQ, 40\nXYZ, EQ, 50\n"
    files = {"18122026": day1, "17122026": day2}
    out = X.fetch_delivery(date(2026, 12, 18), sessions=2, getter=lambda u: files.get(u.split("_")[-1].split(".")[0]))
    assert out["ABC"] == {"today": 60.0, "avg5": 50.0, "date": "2026-12-18"} and out["XYZ"]["avg5"] == 40.0
    assert X.fetch_delivery(date(2026, 12, 18), getter=lambda u: None) == {}


def test_scheduler_due_rule():
    ist = lambda y, m, d, h, mi: datetime(y, m, d, h, mi, tzinfo=X.IST).astimezone(timezone.utc)
    assert X.due(ist(2026, 12, 21, 16, 45), "16:30", None)                       # Monday after 16:30
    assert not X.due(ist(2026, 12, 21, 16, 10), "16:30", None)                   # too early
    assert not X.due(ist(2026, 12, 21, 16, 45), "16:30", "2026-12-21")           # already ran today
    assert not X.due(ist(2026, 12, 20, 17, 0), "16:30", None)                    # Sunday
    assert not X.due(ist(2026, 12, 21, 17, 0), "garbage", None)


def test_signal_log_and_alert_state_written_and_deduped(monkeypatch):
    res = run_full(monkeypatch)
    sigs = store.load_signals()
    assert {s["list_name"] for s in sigs} >= {"momentum", "meanrev"} and sum(1 for s in sigs if s["list_name"] == "momentum") == 25
    run_full(monkeypatch)                                                          # same day again -> no duplicates
    assert len(store.load_signals()) == len(sigs)
    assert store.kv_get("mvmr_alert_state")["mom"]


# ---------------- store (Supabase mocked) ----------------
def test_store_supabase_paths_and_fallback(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "k")
    calls = []

    class R:
        def __init__(self, data): self._d = data
        def json(self): return self._d
    def fake(method, path, **kw):
        calls.append((method, path, kw.get("headers", {}).get("Prefer")))
        return R([{"value": {"a": 1}}] if path.startswith("kv_store?key") else [])
    monkeypatch.setattr(store, "_req", fake)
    assert store.backend_name() == "supabase" and store.kv_get("k1") == {"a": 1}
    store.kv_set("k1", {"a": 2})
    store.append_signals([{"run_date": "2026-12-18", "list_name": "momentum", "symbol": "X", "entry_price": 1, "rank": 1, "extra": {}}])
    assert any(c[0] == "POST" and "on_conflict" in c[1] and "ignore-duplicates" in c[2] for c in calls)
    def boom(*a, **k): raise RuntimeError("down")
    monkeypatch.setattr(store, "_req", boom)
    store.kv_set("k2", {"b": 1})                                                    # falls back to the local file
    assert store.kv_get("k2") == {"b": 1} and store.last_error


# ---------------- alerts ----------------
def test_alert_diff_and_send(monkeypatch):
    def res(state, rows_m, rows_r, exited=(), first=False):
        return {"regime": {"state": state, "action": "act"}, "data_as_of": "2026-12-18",
                "momentum": {"rows": rows_m, "exited": list(exited), "first_run": first}, "meanrev": {"rows": rows_r}}
    mk = lambda s, d, st="HOLD": {"symbol": s, "status": st, "tech": {"supertrend": {"dir": d}}, "price": 10, "rsi14": 25}
    prev_res = res("GREEN", [mk("A", "green"), mk("B", "green")], [{**mk("C", "red"), "full_signal": False}])
    msgs, state = alerts.build_alerts(None, prev_res)
    assert msgs == [] and state["mom"] == ["A", "B"]
    new_res = res("AMBER", [mk("A", "red"), mk("D", "green", "NEW")], [{**mk("C", "red"), "full_signal": True}], exited=["B"])
    msgs, _ = alerts.build_alerts(state, new_res)
    text = "\n".join(msgs)
    assert "GREEN -> AMBER" in text and "new entries: D" in text and "dropped out: B" in text and "new full signals: C" in text and "A green->red" in text
    assert alerts.channels() == []
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t"); monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(alerts, "_telegram", lambda text: sent.append(text) or "sent")
    assert alerts.channels() == ["telegram"] and alerts.send("hello") == {"telegram": "sent"} and sent == ["hello"]


# ---------------- backtests ----------------
def synthetic_prices(n_stocks=40, days=900, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-12-18", periods=days)
    out = {}
    for i in range(n_stocks):
        drift = (i - n_stocks / 2) / n_stocks * 0.0016                   # persistent winners and losers -> momentum exists
        r = rng.normal(drift, 0.014, days)
        c = 100 * np.cumprod(1 + r)
        out[f"S{i:02d}.NS"] = pd.DataFrame({"Close": c, "Volume": np.full(days, 2e6)}, index=idx)
    return out


def test_momentum_backtest_beats_universe_when_trends_persist():
    px = synthetic_prices()
    C, V = BT._frames(px)
    r = BT.momentum_backtest(C, V, None, top_n=10, cost_bps=30)
    assert r["months"] >= 20 and r["strategy_net"]["cagr_pct"] > r["equal_weight_universe"]["cagr_pct"]
    assert r["strategy_gross"]["total_return_pct"] >= r["strategy_net"]["total_return_pct"] and r["avg_monthly_turnover_pct"] < 100
    assert len(r["curve"]["dates"]) == len(r["curve"]["strategy"]) == r["months"]
    nocost = BT.momentum_backtest(C, V, None, top_n=10, cost_bps=0)
    assert nocost["strategy_net"]["total_return_pct"] == pytest.approx(nocost["strategy_gross"]["total_return_pct"])


def test_meanrev_backtest_produces_trades_and_costs_hurt():
    px = synthetic_prices(n_stocks=60, seed=9)
    C, V = BT._frames(px)
    r = BT.meanrev_backtest(C, V, None, cost_bps=30, rsi_max=35, z_max=-1.5, bucket=20)
    assert "error" not in r and r["trade_stats"]["trades"] > 5
    assert set(r["trade_stats"]["exits"]) == {"target", "rsi>50", "stop", "time"} and len(r["sensitivity"]) == 9
    free = BT.meanrev_backtest(C, V, None, cost_bps=0, rsi_max=35, z_max=-1.5, bucket=20)
    assert free["portfolio"]["total_return_pct"] >= r["portfolio"]["total_return_pct"]
    assert all(t["days"] <= 10 for t in r["recent_trades"])


def test_backtest_api_flow(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main
    from backend.mvmr import api
    c = TestClient(main.app)
    api._bt_worker(30.0)                                                            # no cached prices yet
    assert api._bt["status"] == "error" and "run the filter" in api._bt["error"]
    with open(tmp_path / E.PRICE_CACHE, "wb") as f:
        pickle.dump({"v": 2, "ts": 0, "period": "4y", "data": synthetic_prices(30)}, f)
    monkeypatch.setattr(api, "download_history", lambda t, period="4y": {})
    api._bt_worker(30.0)
    assert api._bt["status"] == "done", api._bt
    j = c.get("/api/mvmr/backtest/results").json()
    assert j["momentum"]["months"] > 12 and j["meanrev"]["portfolio"] and len(j["assumptions"]) >= 5
    assert c.post("/api/mvmr/backtest/run?cost_bps=999").status_code == 400


# ---------------- scorecard ----------------
def test_scorecard_returns_vs_nifty():
    idx = pd.bdate_range(end="2026-12-18", periods=60)
    up = pd.DataFrame({"Close": np.linspace(100, 130, 60), "Volume": 1.0}, index=idx)
    dn = pd.DataFrame({"Close": np.linspace(100, 90, 60), "Volume": 1.0}, index=idx)
    nifty = pd.DataFrame({"Close": np.linspace(100, 105, 60), "Volume": 1.0}, index=idx)
    d0 = str(idx[10].date())
    entry_up, entry_dn = float(up["Close"].iloc[10]), float(dn["Close"].iloc[10])
    sigs = [{"run_date": d0, "list_name": "momentum", "symbol": "UP", "entry_price": entry_up},
            {"run_date": d0, "list_name": "momentum", "symbol": "DN", "entry_price": entry_dn}]
    out = SC.build_scorecard(downloader=lambda t, period="2y": {"UP.NS": up, "DN.NS": dn, "^NSEI": nifty}, signals=sigs)
    row = out["runs"][0]
    assert row["picks"] == 2 and row["priced"] == 2 and row["hit_rate_pct"] == 50.0
    assert row["after_21d_avg_pct"] is not None and row["nifty_return_pct"] > 0 and row["excess_pct"] is not None
    assert SC.build_scorecard(signals=[])["runs"] == []
