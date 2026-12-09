"""After every tick: health check + Telegram alerts. Never raises."""

from __future__ import annotations

import os


def observe(market, store, state, p, now, split, sess, closed, opened, old_gate, log=print):
    from . import health, notify
    try:
        new_issues = []
        issues, resolved = health.evaluate(market, state, now, split, sess, p)
        seen = set(state.get("_health_seen") or [])
        for i in issues:
            if i["id"] not in seen:
                new_issues.append(i)
        state["_health_seen"] = [i["id"] for i in issues]
        n = notify.Notifier(market, state, os.path.dirname(store.dir), p)
        if p.get("telegram", True):
            cur = market.currency
            for t in closed:
                notify.trade_close(n, t, cur)
            for pos in opened:
                notify.trade_open(n, pos, cur)
            notify.health_change(n, [i for i in new_issues if i["code"] != "telegram"], resolved)
            notify.gate_change(n, old_gate, state.get("gate"))
            if sess and now >= sess[1] and (state.get("day") or {}).get("trades"):
                notify.day_summary(n, state, cur, sess[0].astimezone(market.tz).date().isoformat())
            n.flush()
            if state.get("_telegram") and "telegram:telegram" not in state["_health_seen"]:
                health.evaluate(market, state, now, None, None, p)  # surface the telegram problem now
    except Exception as e:
        log("[%s] monitor error: %r" % (market.name, e))
