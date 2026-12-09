"""Health monitor: what is broken right now, in plain words, with the fix.

Data adapters call note() when a request fails; the engine calls evaluate()
every tick, which turns those errors plus its own checks into a short list of
issues saved in state["health"] (shown on the dashboard and sent to Telegram):

  token    - broker/data key rejected (HTTP 401/403): needs a new token
  network  - cannot reach a data server (DNS, timeout, connection refused)
  limit    - too many requests (HTTP 429)
  data     - market is open but the newest candle is late / missing
  lab      - Strategy Lab result too old
  news     - news feed failing (minor)
  telegram - phone alerts not set up / failing (minor)
"""

from __future__ import annotations

import datetime as dt
import threading
import urllib.error

_lock = threading.Lock()
_events = []

FIX = {
    "token": "Generate a fresh token and update it in GitHub secrets (or config/keys.json). Upstox tokens expire every day around 3:30 AM IST.",
    "network": "Usually temporary; the bot retries every minute. If it lasts more than 30 minutes, the data server may be down.",
    "limit": "The data server is rate-limiting us; the bot slows down and retries by itself.",
    "data": "No fresh candles from the data feed. Check the token / network alerts; if none, the exchange feed is delayed.",
    "lab": "The nightly Strategy Lab did not run. The keeper restarts it automatically; check the GitHub Actions 'lab' workflow.",
    "news": "News headlines could not be loaded. Trading continues without the news pause.",
    "telegram": "Phone alerts: create a bot with @BotFather, add its token as the GitHub secret TELEGRAM_BOT_TOKEN, then send /start to the bot.",
    "alpaca": "Alpaca rejected the key, so US runs on free Yahoo data with paper fills (works fine). For Alpaca, create a PAPER key (starts with PK) and update ALPACA_API_KEY / ALPACA_API_SECRET.",
    "tick": "A bot cycle crashed; it retries next minute. If it keeps happening, the code needs a fix.",
}
TITLE = {"token": "API token expired / rejected", "network": "Network problem", "limit": "Rate limited by data server",
         "data": "Market data late", "lab": "Strategy Lab result old", "news": "News feed down",
         "telegram": "Telegram alerts not working", "alpaca": "Alpaca key not working (using Yahoo)", "tick": "Bot cycle error"}
LEVEL = {"token": "error", "network": "error", "data": "error", "tick": "error", "limit": "warn", "lab": "warn",
         "news": "info", "telegram": "info", "alpaca": "info"}


def classify(err):
    s = str(err)
    status = getattr(err, "status", None) or getattr(err, "code", None)
    if status in (401, 403) or " 401 " in s or "HTTP 401" in s or "HTTP 403" in s or "unauthorized" in s.lower() \
            or "UDAPI100050" in s or "Invalid token" in s:
        return "token"
    if status == 429 or "HTTP 429" in s:
        return "limit"
    if isinstance(err, (urllib.error.URLError, TimeoutError, ConnectionError, OSError)) or "timed out" in s \
            or "Tunnel connection failed" in s or "Name or service not known" in s:
        return "network"
    return "network" if "urlopen error" in s else "tick"


def note(source, err, kind=None):
    """Record a failure (thread safe). source: 'upstox', 'yahoo', 'alpaca', 'news'..."""
    k = kind or classify(err)
    with _lock:
        _events.append({"kind": k, "source": source, "detail": str(err)[:160],
                        "t": dt.datetime.now(dt.timezone.utc).isoformat()})
        del _events[:-200]


def drain():
    with _lock:
        out = list(_events)
        _events.clear()
    return out


def evaluate(market, state, now, split=None, sess=None, p=None):
    """Builds state["health"] = {status, issues[], checked}. Issues persist with
    their first-seen time until a tick passes without them."""
    p = p or {}
    issues = {}
    errs = drain()
    for e in errs:
        key = e["kind"] + ":" + e["source"]
        it = issues.setdefault(key, {"code": e["kind"], "source": e["source"], "count": 0, "detail": e["detail"]})
        it["count"] += 1
    # data freshness while the market is open
    if sess and split is not None:
        open_dt, close_dt = sess
        if open_dt + dt.timedelta(minutes=20) <= now < close_dt:
            step = dt.timedelta(minutes=p.get("interval_min", 5))
            latest = None
            for day, _ in split.values():
                if day:
                    latest = max(latest or day[-1].t, day[-1].t)
            late_min = (now - (latest + step)).total_seconds() / 60 if latest else None
            limit = p.get("data_late_min", 15)
            if latest is None or late_min > limit:
                issues["data:feed"] = {"code": "data", "source": "feed", "count": 1,
                                       "detail": "no candle today" if latest is None else
                                       "newest candle is %.0f min old (limit %d)" % (late_min, limit)}
    if getattr(market, "alpaca_error", None) and p.get("warn_alpaca", True):
        issues["alpaca:alpaca"] = {"code": "alpaca", "source": "alpaca", "count": 1, "detail": market.alpaca_error}
    lab = state.get("_lab_ran_at")
    if lab and (now - dt.datetime.fromisoformat(lab)).total_seconds() > 36 * 3600:
        issues["lab:lab"] = {"code": "lab", "source": "lab", "count": 1, "detail": "last run %s" % lab[:16]}
    n = state.get("news") or {}
    if n.get("ok") is False:
        issues["news:news"] = {"code": "news", "source": "news", "count": 1, "detail": n.get("error", "")}
    tg = state.get("_telegram")
    if tg:
        issues["telegram:telegram"] = {"code": "telegram", "source": "telegram", "count": 1, "detail": tg}
    old = {i["id"]: i for i in (state.get("health") or {}).get("issues", [])}
    # hysteresis: a one-off error stays listed for 10 minutes, so alerts do not flap
    for k, o in old.items():
        if k not in issues and o["code"] in ("token", "network", "limit", "tick") and \
                (now - dt.datetime.fromisoformat(o["last"])).total_seconds() < 600:
            issues[k] = {kk: o[kk] for kk in ("code", "source", "count", "detail")}
            issues[k]["_keep_last"] = o["last"]
    out = []
    for key, it in issues.items():
        prev = old.get(key)
        out.append(dict(it, id=key, level=LEVEL.get(it["code"], "warn"), title=TITLE.get(it["code"], it["code"]),
                        fix=FIX.get(it["code"], ""), since=(prev or {}).get("since", now.isoformat()),
                        last=it.pop("_keep_last", None) or now.isoformat()))
    rank = {"error": 2, "warn": 1, "info": 0}
    worst = max((rank[i["level"]] for i in out), default=-1)
    status = {2: "error", 1: "warn", 0: "ok", -1: "ok"}[worst]
    resolved = [o for k, o in old.items() if k not in issues]
    state["health"] = {"status": status, "issues": out, "checked": now.isoformat()}
    return out, resolved
