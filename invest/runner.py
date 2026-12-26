"""Connects the investor to the world: candles in, state and dashboard out."""

from __future__ import annotations

import datetime as dt
import json
import os

from core import http
from core.bars import UTC, parse_ts
from core.store import Store

from . import bot, control, data

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def config():
    with open(os.path.join(ROOT, "config", "invest.json")) as f:
        return json.load(f)


def study():
    """The backtest the current rules were taken from."""
    with open(os.path.join(ROOT, "config", "invest-study.json")) as f:
        return json.load(f)


def holidays():
    with open(os.path.join(ROOT, "config", "markets", "india.json")) as f:
        return set(json.load(f)["holidays"])


def today_bars(keys, log=print):
    """{symbol: [[utc time, o, h, l, c]]} one-minute candles of today; no token needed."""
    def one(item):
        c = ((data.get("/v3/historical-candle/intraday/%s/minutes/1" % data.q(item[1]), retries=1, timeout=12) or {}).get("data") or {}).get("candles") or []
        rows = [[parse_ts(x[0]).astimezone(UTC).isoformat(timespec="seconds")] + [float(v) for v in x[1:5]] for x in c]
        return sorted(rows)
    out, bad = {}, []
    for (s, _), r in http.pmap(one, keys.items(), workers=6):
        if isinstance(r, Exception):
            bad.append("%s %s" % (s, str(r)[:80]))
        elif r:
            out[s] = r
    if bad:
        log("[invest] no price for %d stocks, e.g. %s" % (len(bad), bad[0]))
    return out


def old_close(st):
    """For split_adjust: the close of a past day on today's scale."""
    def get(sym, day):
        if not day:
            return None
        d = dt.date.fromisoformat(day)
        rows = data.fetch_daily(st["positions"][sym]["key"], d, d)
        return rows[-1][4] if rows else None
    return get


def tick(data_dir, now=None, bars=None):
    """One step of the paper account. Returns the state."""
    now = now or dt.datetime.now(UTC)
    cfg, store = config(), Store(data_dir, "invest")
    st = store.read_json("state.json") or bot.new_state(cfg, now)
    plan = store.read_json("plan.json")
    ctl, joined = control.read(cfg, st.get("control"))
    keys = {s: p["key"] for s, p in st["positions"].items()}
    keys.update({p["symbol"]: p["key"] for p in ((plan or {}).get("buy") or [])[:15] + ((plan or {}).get("quick") or [])})
    bars = today_bars(keys) if bars is None else bars
    bot.tick(st, plan, ctl, bars, now, old_close(st), cfg["rules"].get("quick"))
    st["control"], st["control_joined"] = ctl, joined
    store.write_json("state.json", st)
    return st


def document(data_dir, now=None):
    """What the Groww tab shows."""
    cfg, store = config(), Store(data_dir, "invest")
    now = now or dt.datetime.now(UTC)
    st = store.read_json("state.json") or bot.new_state(cfg, now)
    ctl = st.get("control") or control.start(cfg["defaults"])
    rule = cfg["rules"].get("quick")
    eq, loan = bot.equity(st), max(0.0, -st["cash"])
    plan = store.read_json("plan.json")
    ipo = store.read_json("ipo.json") or {}
    return {"at": now.isoformat(timespec="seconds"), "mode": st["mode"], "equity": round(eq, 2), "put_in": st["put_in"], "cash": round(st["cash"], 2),
            "return_pct": round((eq / st["units"] - 1) * 100, 2) if st["units"] else 0.0, "invested": round(eq - st["cash"], 2), "loan": round(loan, 2),
            "interest_day": round(bot.costs.interest(loan), 2), "mtf_left": round(max(0.0, eq * rule["frac"] - loan)) if rule else 0, "mtf_rule": rule, "charges": round(st["charges"], 2),
            "positions": [dict({k: p[k] for k in ("name", "qty", "entry", "stop", "target", "last", "mtf", "kind", "since")}, symbol=s) for s, p in sorted(st["positions"].items())],
            "cards": list(st["cards"].values()), "trades": st["trades"][-40:], "log": st["log"][-20:], "curve": st["curve"][-400:],
            "control": {k: ctl[k] for k in ("auto_buy", "auto_sell", "stop_all", "seen")}, "joined": st.get("control_joined", False),
            "plan": plan, "orders": bot.preview(st, plan, ctl, now, rule), "suggest": bot.suggest(st, plan, ctl, now), "ipos": ipo.get("list") or [], "ipo_error": ipo.get("error"), "study": store.read_json("study.json") or study()}


def publish(data_dir):
    from core import live
    return live.push(ROOT, "invest.json", document(data_dir))
