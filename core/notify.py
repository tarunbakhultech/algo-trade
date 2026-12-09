"""Telegram phone alerts (free). Setup, once:
  1. In Telegram open @BotFather, send /newbot, pick a name -> you get a token.
  2. Add it to GitHub: repo Settings -> Secrets -> Actions -> TELEGRAM_BOT_TOKEN.
  3. Open your new bot in Telegram and send /start.
The bot finds your chat id by itself (getUpdates) and remembers it in
data/telegram.json; TELEGRAM_CHAT_ID overrides it. Without a token nothing is
sent and the dashboard shows "Telegram alerts not set up".

What is sent: every trade opened/closed, partial bookings, health problems
(token expired, network down, data late...) and when they are fixed, strategy
changes (Lab pick, probation, watch-only), circuit breaker, daily summary.
Messages are de-duplicated; at most `max_per_hour` per market.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.parse
import urllib.request

API = "https://api.telegram.org/bot%s/%s"
FLAG = {"india": "🇮🇳", "indexopt": "🇮🇳", "us": "🇺🇸", "usopt": "🇺🇸", "forex": "💱"}


def _token():
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def _call(method, params, timeout=8):
    url = API % (_token(), method)
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=timeout) as r:
        return json.loads(r.read())


def _chat_id(data_dir):
    cid = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if cid:
        return cid
    path = os.path.join(data_dir or ".", "telegram.json")
    try:
        with open(path) as f:
            cid = json.load(f).get("chat_id")
        if cid:
            return str(cid)
    except (FileNotFoundError, ValueError):
        pass
    res = _call("getUpdates", {"limit": 20})
    for u in reversed(res.get("result") or []):
        chat = (u.get("message") or {}).get("chat") or {}
        if chat.get("type") == "private" and chat.get("id"):
            with open(path, "w") as f:
                json.dump({"chat_id": chat["id"], "found": dt.datetime.now(dt.timezone.utc).isoformat()}, f)
            return str(chat["id"])
    return None


class Notifier:
    """One per market tick: collect messages, flush once."""

    def __init__(self, market, state, data_dir=None, p=None):
        self.market, self.state, self.p = market, state, p or {}
        self.data_dir = data_dir
        self.msgs = []

    def add(self, text, key=None):
        sent = self.state.setdefault("_notified", [])
        if key and key in sent:
            return
        if key:
            sent.append(key)
            del sent[:-300]
        self.msgs.append(text)

    def flush(self):
        if not self.msgs:
            return
        if not _token():
            self.state["_telegram"] = "not set up (no TELEGRAM_BOT_TOKEN)"
            self.msgs = []
            return
        now = dt.datetime.now(dt.timezone.utc)
        hour = now.strftime("%Y%m%d%H")
        rate = self.state.setdefault("_tg_rate", {})
        if rate.get("h") != hour:
            rate.update(h=hour, n=0)
        room = self.p.get("tg_max_per_hour", 40) - rate["n"]
        if room <= 0:
            self.msgs = []
            return
        head = "%s <b>%s</b>" % (FLAG.get(self.market.name, "🤖"), self.market.name.upper())
        text = head + "\n" + "\n\n".join(self.msgs[:12])
        if len(self.msgs) > 12:
            text += "\n\n…and %d more (see dashboard)" % (len(self.msgs) - 12)
        try:
            cid = _chat_id(self.data_dir)
            if not cid:
                self.state["_telegram"] = "token set, but no chat yet: open your bot in Telegram and send /start"
            else:
                _call("sendMessage", {"chat_id": cid, "text": text[:4000], "parse_mode": "HTML",
                                      "disable_web_page_preview": "true"})
                rate["n"] += 1
                self.state.pop("_telegram", None)
        except Exception as e:
            self.state["_telegram"] = "send failed: %s" % str(e)[:100]
        self.msgs = []


def money(v, cur):
    sym = "₹" if cur == "INR" else "$"
    return ("-" if v < 0 else "+") + sym + format(abs(v), ",.0f" if abs(v) >= 100 else ",.2f")


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def trade_open(n, pos, cur):
    f = pos.get("features") or {}
    name = pos.get("option_name") or pos["symbol"]
    side = "BUY" if pos["side"] == "long" else "SELL"
    n.add("🟢 <b>%s %s</b> x%s @ %.2f\nstop %.2f · target %.2f\n%s%s" % (
        side, esc(name), pos["qty"], pos["entry"], pos["stop"], pos["target"],
        esc(f.get("setup") or ""), (" · " + esc(f["candle"])) if f.get("candle") else ""), key="open:" + pos["id"])


def trade_close(n, t, cur):
    f = t.get("features") or {}
    name = f.get("option") or t["symbol"]
    icon = "✅" if t["pnl"] > 0 else "🔴"
    why = {"target": "target hit", "stop": "stop-loss", "partial": "half booked", "eod": "market close",
           "time": "time limit"}.get(t["reason"], t["reason"])
    n.add("%s <b>%s</b> %s: <b>%s</b> (%+.2fR)" % (icon, esc(name), why, money(t["pnl"], cur), t.get("r", 0)),
          key="close:%s:%s:%s" % (t["id"], t["reason"], t["qty"]))


def health_change(n, new, resolved):
    for i in new:
        icon = {"error": "🚨", "warn": "⚠️", "info": "ℹ️"}[i["level"]]
        n.add("%s <b>%s</b>\n%s\n<i>Fix:</i> %s" % (icon, esc(i["title"]), esc(i["detail"]), esc(i["fix"])),
              key="health:%s:%s" % (i["id"], i["since"]))
    for i in resolved:
        if i["level"] != "info":
            n.add("✅ Fixed: %s" % esc(i["title"]), key="fixed:%s:%s" % (i["id"], i["since"]))


def gate_change(n, old, new):
    if not new:
        return
    o = (old or {})
    if new.get("breaker") and not o.get("breaker"):
        n.add("🛑 <b>Circuit breaker</b>: %s. No new trades until the Strategy Lab finds a working strategy." %
              esc(new["breaker"]["why"]))
    elif (o.get("active"), bool(o.get("paused"))) != (new.get("active"), bool(new.get("paused"))):
        if new.get("paused"):
            n.add("⏸ <b>Watch only</b>: %s" % esc(new.get("why") or ""))
        else:
            n.add("▶️ <b>Trading with</b> %s" % esc(new.get("active") or ""))


def day_summary(n, state, cur, date):
    d = state.get("day") or {}
    n.add("📊 <b>Day summary %s</b>: %d trades, P&amp;L %s, balance %s" % (
        date, d.get("trades", 0), money(d.get("realized", 0.0), cur), money(state.get("balance", 0), cur)[1:]),
        key="day:" + date)


def send_simple(text, data_dir=None):
    """One-off message outside a market tick (keeper, Strategy Lab). Never raises."""
    if not _token():
        return False
    try:
        cid = _chat_id(data_dir)
        if cid:
            _call("sendMessage", {"chat_id": cid, "text": text[:4000], "parse_mode": "HTML"})
            return True
    except Exception as e:
        print("[telegram] %r" % (e,))
    return False
