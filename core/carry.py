"""Carry forward (index options, paper): at the end of the day the bot itself decides
whether an open option is worth keeping till the next session.

Rules first, the same in the replay and live. All of them must hold:
  * the trade is at least min_r in profit (a loser is never carried in the hope it recovers);
  * the index still agrees: Supertrend on the trade's side, the close near the day's extreme,
    and the partner index not pointing the other way;
  * time: the next session is at most max_gap_days away and the option does not expire on it;
  * size: the whole premium is at most max_value_pct of the capital. A gap can jump over any
    stop, so the premium is what one night can really cost.
Live, the news and the AI come on top and can only say no.

A carried trade keeps its stop, moved to the entry at least. It counts from the first
minute of the next session, and a trade is carried max_nights times at most.
"""

from __future__ import annotations

import datetime as dt

from . import analysis

RULES = {"min_r": 1.0, "close_pct": 0.3, "max_gap_days": 1, "max_value_pct": 5.0, "max_nights": 1}


def next_session(market, day):
    for i in range(1, 8):
        s = market.session_for_day(day + dt.timedelta(days=i))
        if s:
            return s
    return None


def carried(pos, day):
    """True on the evening the trade was carried: it is not sold at this day's end."""
    return pos.get("carried_on") == day.isoformat()


def check(market, pos, day_bars, hist, reads, prem, capital, p, day):
    """(ok, why): the rules, on completed index bars only."""
    c, sp = dict(RULES, **(p.get("carry") or {})), pos["spot"]
    sg = 1 if sp["side"] == "long" else -1
    if pos.get("nights", 0) >= c["max_nights"]:
        return False, "already carried once"
    nxt = next_session(market, day)
    if not nxt:
        return False, "next session not known"
    nd = nxt[0].astimezone(market.tz).date()
    if (nd - day).days > c["max_gap_days"]:
        return False, "weekend or holiday ahead"
    if dt.date.fromisoformat(pos["option"]["expiry"]) <= nd:
        return False, "the option expires next session"
    if not day_bars:
        return False, "no candles"
    px, risk = day_bars[-1].c, abs(sp["entry"] - sp["initial_stop"])
    r = (px - sp["entry"]) * sg / risk if risk else 0.0
    if r < c["min_r"]:
        return False, "profit only %.1fR" % r
    if prem * pos["qty"] > capital * c["max_value_pct"] / 100.0:
        return False, "premium above %.0f%% of the capital" % c["max_value_pct"]
    hi, lo = max(b.h for b in day_bars), min(b.l for b in day_bars)
    off = ((hi - px) if sg > 0 else (px - lo)) / (hi - lo) if hi > lo else 1.0
    if off > c["close_pct"]:
        return False, "not closing near the day's %s" % ("high" if sg > 0 else "low")
    st, _ = analysis.supertrend((hist + day_bars)[-120:])
    if st * sg <= 0:
        return False, "Supertrend turned"
    ctx = analysis.ctx_for(market.config.get("context") or {}, pos["symbol"], reads)
    if ctx and ctx["index"]["bias"] == ("bearish" if sg > 0 else "bullish"):
        return False, "%s points the other way" % ctx["index"]["name"]
    return True, "+%.1fR, closing near the day's %s, trend agrees" % (r, "high" if sg > 0 else "low")


def news_block(state, side, now, p):
    """Why the headlines argue against holding overnight, or None. Old or missing news is a no."""
    if (state.get("gate") or {}).get("breaker"):
        return "the circuit breaker is on"
    n = state.get("news") or {}
    if not n.get("ok") or not n.get("at") or (now - dt.datetime.fromisoformat(n["at"])).total_seconds() > 3600:
        return "no fresh news to judge the night"
    good, bad = ("bullish", "bearish") if side == "long" else ("bearish", "bullish")
    tone = [i["tone"] for i in n.get("items") or [] if (now - dt.datetime.fromisoformat(i["t"])).total_seconds() < 6 * 3600]
    if tone.count(bad) > tone.count(good):
        return "news leans %s (%d against %d)" % (bad, tone.count(bad), tone.count(good))
    for i in n.get("items") or []:
        if i.get("high") and i["tone"] != good and (now - dt.datetime.fromisoformat(i["t"])).total_seconds() < 7200:
            return "big news: %s" % i["title"][:80]
    return None


def apply(market, pos, day):
    """Marks the trade as carried: stop at the entry or better, clock restarts next session."""
    sp, nxt = pos["spot"], next_session(market, day)
    sp["stop"] = max(sp["stop"], sp["entry"]) if sp["side"] == "long" else min(sp["stop"], sp["entry"])
    sp["opened_at"] = nxt[0].isoformat()       # the holding time limit counts from there
    pos.update(carried_on=day.isoformat(), carried_to=nxt[0].isoformat(), nights=pos.get("nights", 0) + 1, waited=True)
    pos["features"]["carried"] = pos["nights"]
