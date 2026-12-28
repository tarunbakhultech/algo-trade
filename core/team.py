"""The bot as a team: who does what, and how each one is doing right now.

This is a view, not a second engine. Every member is a real module that already
runs on its own; the order of power is fixed in code: the risk manager can stop
anyone, and Claude can only make the bot more careful.
"""

from __future__ import annotations

import datetime as dt


def _ago_h(t, now):
    return (now - dt.datetime.fromisoformat(t)).total_seconds() / 3600 if t else None


def roster(parts, claude, studies, now):
    """parts: {market: build_summary()}, claude: claude_brain.summary(), studies: {market: study.json}."""
    out = []

    def add(name, job, state, now_doing, power=None):
        out.append({"name": name, "job": job, "state": state, "now": now_doing, "power": power})

    P = list(parts.values())
    bad = [i for s in P for i in ((s.get("health") or {}).get("issues") or []) if i.get("level") in ("warn", "error")]
    candles = sum((x or {}).get("candles") or 0 for x in studies.values())
    add("Data engineer", "Brings live and past data from Upstox and checks it", "problem" if bad else "ok",
        bad[0].get("title") if bad else ("%s candles on record, live feed is fine" % f"{candles:,}" if candles else "Live feed is fine"))

    dec = [d for s in P for d in (s.get("decisions") or [])]
    add("Chart analyst", "Reads structure, BOS/CHoCH, liquidity, trend and candles", "ok",
        "Looked at %d setups today" % len(dec) if dec else "No setup found yet today")

    news = next((s["news"] for s in P if s.get("news")), None) or {}
    hot = [i for i in news.get("items") or [] if i.get("high")]
    add("News desk", "Watches headlines and pauses trading on big news", "ok" if news.get("ok") is not False else "problem",
        "%d headlines, %d big" % (len(news.get("items") or []), len(hot)) if news else "Starts with the session")

    m = claude.get("meter") or {}
    plan = claude.get("plan") or {}
    on = m.get("status") == "on"
    add("Strategist (%s)" % (m.get("provider") or "AI"), "Morning plan and the last yes / no before a trade", "ok" if on else "off",
        plan.get("summary") or ("Gives a plan in the next session" if on else "Waiting for an API key" if m.get("status") == "no_key" else "Off for now, the rules are running"),
        "can only stop a trade or cut its risk")

    gates = [s.get("gate") or {} for s in P]
    stop = [g for g in gates if g.get("breaker")]
    dd = max([g.get("dd_pct") or 0 for g in gates] or [0])
    add("Risk manager", "Size and stop of every trade, daily loss limit and circuit breaker", "stop" if stop else "ok",
        "Circuit breaker is on, no new trades" if stop else "Pool is %.1f%% below its peak, limit 6%%" % dd, "can stop everyone")

    opens = sum(len(s.get("open_positions") or []) for s in P)
    done = sum((s.get("today") or {}).get("trades", 0) for s in P)
    add("Execution trader", "Places paper orders, checks stops and targets every minute", "ok",
        "%d open, %d taken today" % (opens, done))

    night = claude.get("night") or {}
    ex = night.get("experiments") or []
    add("Auditor", "Checks the day's trades at night and tests new settings", "ok" if night.get("date") else "off",
        "%s: %d tests, %d adopted" % (night["date"], len(ex), sum(e["verdict"] == "adopted" for e in ex)) if night.get("date") else "First review tonight")

    st = [x for x in studies.values() if x]
    age = min([_ago_h(x.get("at"), now) for x in st] or [None], key=lambda v: 1e9 if v is None else v)
    add("Trainer", "Practises every week on data since 2022", "ok" if st and age < 24 * 10 else "off",
        "Practised on %s signals, %d strategies passed" % (f"{sum(x['signals'] for x in st):,}", sum(len((x.get("playbook") or {}).get("entries") or [])
                                                      for x in st if (x.get("playbook") or {}).get("approved"))) if st else "First training is due")
    return out
