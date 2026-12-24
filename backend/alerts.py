"""Optional alerts (Telegram and/or email) when the screener's lists change.

Configure with env vars:  TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID   and/or
                          SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, ALERT_EMAIL_TO, ALERT_EMAIL_FROM.
Nothing is sent when no channel is configured.
"""
from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage


def channels() -> list[str]:
    out = []
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        out.append("telegram")
    if os.environ.get("SMTP_HOST") and os.environ.get("ALERT_EMAIL_TO"):
        out.append("email")
    return out


def _telegram(text: str) -> str:
    import requests
    tok, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    for i in range(0, len(text), 3800):
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", json={"chat_id": chat, "text": text[i:i + 3800]}, timeout=15)
        r.raise_for_status()
    return "sent"


def _email(text: str, subject: str) -> str:
    m = EmailMessage()
    m["Subject"], m["To"] = subject, os.environ["ALERT_EMAIL_TO"]
    m["From"] = os.environ.get("ALERT_EMAIL_FROM") or os.environ.get("SMTP_USER") or os.environ["ALERT_EMAIL_TO"]
    m.set_content(text)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
        s.starttls()
        if os.environ.get("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(m)
    return "sent"


def send(text: str, subject: str = "Screener alert") -> dict:
    res = {}
    for ch in channels():
        try:
            res[ch] = _telegram(text) if ch == "telegram" else _email(text, subject)
        except Exception as e:
            res[ch] = f"failed: {type(e).__name__}: {str(e)[:100]}"
    return res


def snapshot_state(res: dict) -> dict:
    rows_m, rows_r = res["momentum"]["rows"], res["meanrev"]["rows"]
    st = {}
    for r in rows_m + rows_r:
        d = ((r.get("tech") or {}).get("supertrend") or {}).get("dir")
        if d:
            st[r["symbol"]] = d
    return {"regime": res["regime"].get("state"), "mom": [r["symbol"] for r in rows_m],
            "mr_full": [r["symbol"] for r in rows_r if r.get("full_signal")], "st": st, "as_of": res.get("data_as_of")}


def build_alerts(prev: dict | None, res: dict) -> tuple[list[str], dict]:
    new = snapshot_state(res)
    if not prev:
        return [], new
    msgs = []
    if prev.get("regime") and new["regime"] != prev["regime"]:
        msgs.append(f"Market regime changed {prev['regime']} -> {new['regime']}. {res['regime'].get('action', '')}")
    mo = res["momentum"]
    if not mo.get("first_run"):
        added = [r["symbol"] for r in mo["rows"] if r.get("status") == "NEW"]
        if added:
            msgs.append("Momentum - new entries: " + ", ".join(added))
        if mo.get("exited"):
            msgs.append("Momentum - dropped out: " + ", ".join(mo["exited"]))
    fresh = [s for s in new["mr_full"] if s not in prev.get("mr_full", [])]
    if fresh:
        det = {r["symbol"]: r for r in res["meanrev"]["rows"]}
        msgs.append("Mean reversion - new full signals: " + ", ".join(f"{s} (Rs {det[s]['price']}, RSI {det[s]['rsi14']})" for s in fresh))
    flips = [f"{s} {prev['st'][s]}->{d}" for s, d in new["st"].items() if s in prev.get("st", {}) and prev["st"][s] != d]
    if flips:
        msgs.append("Supertrend flips: " + ", ".join(flips))
    return msgs, new
