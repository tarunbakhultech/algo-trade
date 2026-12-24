"""After every tick: health check for the dashboard. Never raises."""

from __future__ import annotations


def observe(market, store, state, p, now, split, sess, closed, opened, old_gate, log=print, csplit=None):
    from . import health
    try:
        issues, _ = health.evaluate(market, state, now, split, sess, p)
        state["_health_seen"] = [i["id"] for i in issues]
        state.pop("_telegram", None)  # left over from the removed phone alerts
    except Exception as e:
        log("[%s] monitor error: %r" % (market.name, e))
    try:
        from . import live
        live.observe(market, state, p, now, split, sess, closed, opened, csplit)
    except Exception as e:
        log("[%s] live view error: %r" % (market.name, e))
