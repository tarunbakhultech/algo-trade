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
    add("Data engineer", "Upstox se live aur purana data laata aur jaanchta hai", "problem" if bad else "ok",
        bad[0].get("title") if bad else ("%s candles ka record, live feed theek" % f"{candles:,}" if candles else "Live feed theek"))

    dec = [d for s in P for d in (s.get("decisions") or [])]
    add("Chart analyst", "Structure, BOS/CHoCH, liquidity, trend aur candles padhta hai", "ok",
        "Aaj %d setup dekhe" % len(dec) if dec else "Aaj abhi koi setup nahi mila")

    news = next((s["news"] for s in P if s.get("news")), None) or {}
    hot = [i for i in news.get("items") or [] if i.get("high")]
    add("News desk", "Headlines dekhta hai, badi khabar par trading rokta hai", "ok" if news.get("ok") is not False else "problem",
        "%d headlines, %d badi" % (len(news.get("items") or []), len(hot)) if news else "Session mein shuru hota hai")

    m = claude.get("meter") or {}
    plan = claude.get("plan") or {}
    on = m.get("status") == "on"
    add("Strategist (%s)" % (m.get("provider") or "AI"), "Subah ka plan aur trade se pehle aakhri haan / na", "ok" if on else "off",
        plan.get("summary") or ("Agle session mein plan dega" if on else "API key ka intezaar" if m.get("status") == "no_key" else "Abhi band, rules chal rahe hain"),
        "sirf rok sakta hai ya risk ghata sakta hai")

    gates = [s.get("gate") or {} for s in P]
    stop = [g for g in gates if g.get("breaker")]
    dd = max([g.get("dd_pct") or 0 for g in gates] or [0])
    add("Risk manager", "Har trade ka size, stop, din ki loss limit aur circuit breaker", "stop" if stop else "ok",
        "Circuit breaker laga hai, nayi trade band" if stop else "Pool apne peak se %.1f%% neeche, limit 6%%" % dd, "sabko rok sakta hai")

    opens = sum(len(s.get("open_positions") or []) for s in P)
    done = sum((s.get("today") or {}).get("trades", 0) for s in P)
    add("Execution trader", "Paper order lagata hai, har minute stop aur target dekhta hai", "ok",
        "%d trade khuli, aaj %d li" % (opens, done))

    night = claude.get("night") or {}
    ex = night.get("experiments") or []
    add("Auditor", "Raat ko din ki trades check karta hai aur nayi setting test karta hai", "ok" if night.get("date") else "off",
        "%s: %d test, %d apnaye" % (night["date"], len(ex), sum(e["verdict"] == "adopted" for e in ex)) if night.get("date") else "Pehla review aaj raat")

    st = [x for x in studies.values() if x]
    age = min([_ago_h(x.get("at"), now) for x in st] or [None], key=lambda v: 1e9 if v is None else v)
    add("Trainer", "Har hafte 2022 se ab tak ke data par practice karwata hai", "ok" if st and age < 24 * 10 else "off",
        "%s signals par practice, %d strategy pass" % (f"{sum(x['signals'] for x in st):,}", sum(len((x.get("playbook") or {}).get("entries") or [])
                                                      for x in st if (x.get("playbook") or {}).get("approved"))) if st else "Pehli training baaki")
    return out
