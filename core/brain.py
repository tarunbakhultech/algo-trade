"""TarunAlgo's decision layer: reads the market's mood, adapts the rules for
the day, and sizes risk from the regime, recent results, drawdown and the
weekly goal. Shared by the live engine and the backtest so both behave the same.

Golden rule: nothing here can RAISE risk above the base risk per trade.
Every adjustment is a multiplier <= 1. A missed goal never makes the bot
bet bigger; a reached goal makes it more careful. That is what keeps a bad
week from becoming a blown account.

Regimes (per symbol, from its own last ~2 hours of 5-minute bars):
    trend     price moving one way efficiently       -> bigger target, trailing stop
    range     back-and-forth inside a band           -> smaller target, quick profit
    volatile  candles much bigger than usual         -> half risk, wider stop
    choppy    lots of movement, no direction         -> NO TRADE
"""

from __future__ import annotations

import datetime as dt

from .indicators import atr

DEFAULT_BRAIN = {
    "regime_lookback": 24,          # bars for the efficiency ratio
    "trend_er": 0.35,               # efficiency ratio at or above = trend
    "choppy_er": 0.12,              # below = choppy
    "volatile_x": 1.8,              # ATR vs its usual level at or above = volatile
    "regimes": {
        "trend":    {"trade": True,  "risk_mult": 1.0,  "target_r": 3.0, "trail_atr": 1.5, "trail_start_r": 1.0},
        "range":    {"trade": True,  "risk_mult": 0.75, "target_r": 1.5, "trail_atr": 0.0, "trail_start_r": 1.0},
        "volatile": {"trade": True,  "risk_mult": 0.5,  "target_r": 2.0, "trail_atr": 2.0, "trail_start_r": 1.0, "stop_mult": 1.3},
        "choppy":   {"trade": False, "risk_mult": 0.0,  "target_r": 1.5, "trail_atr": 0.0, "trail_start_r": 1.0},
    },
    "daily_target_pct": 1.0,        # "profit done" level for a normal day
    "trend_day_share": 0.5,         # on a trend day keep going, but stop if it gives back this share of the day's peak
    "weekly_goal_pct": 10.0,        # what the owner wants; only ever makes the bot MORE careful
    "goal_reached_risk_mult": 0.5,
    "recent_n": 10,                 # last N closed trades
    "recent_bad_avg_r": -0.3,       # if their average R is below this, halve risk
    "drawdown_cut_pct": [5.0, 10.0],  # equity drawdown levels -> risk x0.5, x0.25
    "min_risk_mult": 0.1,
}


def brain_params(p):
    b = dict(DEFAULT_BRAIN)
    b.update({k: v for k, v in (p.get("brain") or {}).items() if k != "regimes"})
    regs = {k: dict(v) for k, v in DEFAULT_BRAIN["regimes"].items()}
    for k, v in ((p.get("brain") or {}).get("regimes") or {}).items():
        regs.setdefault(k, {}).update(v)
    b["regimes"] = regs
    return b


def efficiency_ratio(closes):
    if len(closes) < 3:
        return 0.0
    path = sum(abs(b - a) for a, b in zip(closes, closes[1:]))
    return abs(closes[-1] - closes[0]) / path if path else 0.0


def symbol_regime(bars, p):
    """bars: history + today's completed bars, oldest first."""
    b = brain_params(p)
    n = b["regime_lookback"]
    if len(bars) < n + 2:
        return "range", {"er": None, "vol_x": None}
    er = efficiency_ratio([x.c for x in bars[-(n + 1):]])
    now_atr = atr(bars[-15:], 14)
    base = bars[-300:-15] if len(bars) > 60 else bars
    trs = [max(c.h - c.l, abs(c.h - pv.c), abs(c.l - pv.c)) for pv, c in zip(base, base[1:])]
    usual = sorted(trs)[len(trs) // 2] if trs else now_atr
    vol_x = now_atr / usual if usual else 1.0
    if vol_x >= b["volatile_x"]:
        reg = "volatile"
    elif er >= b["trend_er"]:
        reg = "trend"
    elif er < b["choppy_er"]:
        reg = "choppy"
    else:
        reg = "range"
    return reg, {"er": round(er, 3), "vol_x": round(vol_x, 2)}


def market_mood(regimes):
    """Majority regime across the symbols checked this run."""
    if not regimes:
        return "unknown", {}
    counts = {}
    for r in regimes.values():
        counts[r] = counts.get(r, 0) + 1
    mood = max(counts, key=lambda k: (counts[k], k == "trend"))
    return mood, counts


def regime_params(p, regime):
    """Copy of p with the regime's target/trailing/stop applied, or None when
    the regime says no trade."""
    b = brain_params(p)
    r = b["regimes"].get(regime) or b["regimes"]["range"]
    if not r.get("trade", True):
        return None
    q = dict(p)
    q["target_r"] = min(r.get("target_r", p["target_r"]), p.get("max_target_r") or 99.0)
    q["trail_atr"] = r.get("trail_atr", p.get("trail_atr", 0.0))
    q["trail_start_r"] = r.get("trail_start_r", p.get("trail_start_r", 1.0))
    q["stop_atr"] = p["stop_atr"] * r.get("stop_mult", 1.0)
    return q


def week_id(t):
    y, w, _ = t.isocalendar()
    return "%d-W%02d" % (y, w)


def roll_week(state, when, equity):
    wid = week_id(when)
    wk = state.get("week") or {}
    if wk.get("id") != wid:
        state["week"] = {"id": wid, "start_equity": equity, "realized": 0.0}


def decide(state, p, regime, recent_trades, equity, peak_equity, mood=None):
    """Returns dict(allow, risk_mult, notes[]) for a possible new entry."""
    b = brain_params(p)
    notes = []
    r = b["regimes"].get(regime) or b["regimes"]["range"]
    if not r.get("trade", True):
        return {"allow": False, "risk_mult": 0.0, "notes": ["%s market: no trade" % regime]}
    mult = r.get("risk_mult", 1.0)
    if mult < 1:
        notes.append("%s: risk x%.2f" % (regime, mult))

    day = state.get("day", {})
    start = day.get("start_equity") or equity or 1
    day_pct = day.get("realized", 0.0) / start * 100
    peak_pct = day.get("peak_realized", 0.0) / start * 100
    target = b["daily_target_pct"]
    if (mood or regime) != "trend" and day_pct >= target:
        return {"allow": False, "risk_mult": 0.0, "notes": ["profit done for today (+%.2f%%)" % day_pct]}
    if peak_pct >= target and day_pct <= peak_pct * b["trend_day_share"]:
        return {"allow": False, "risk_mult": 0.0,
                "notes": ["protecting today's profit (gave back from +%.2f%%)" % peak_pct]}

    rec = recent_trades[-b["recent_n"]:]
    if len(rec) >= 5 and sum(t.get("r", 0) for t in rec) / len(rec) < b["recent_bad_avg_r"]:
        mult *= 0.5
        notes.append("recent trades weak: risk x0.5")
    if peak_equity and equity < peak_equity:
        dd = (peak_equity - equity) / peak_equity * 100
        cut1, cut2 = b["drawdown_cut_pct"]
        if dd >= cut2:
            mult *= 0.25
            notes.append("drawdown %.1f%%: risk x0.25" % dd)
        elif dd >= cut1:
            mult *= 0.5
            notes.append("drawdown %.1f%%: risk x0.5" % dd)

    wk = state.get("week") or {}
    if wk.get("start_equity"):
        wk_pct = wk.get("realized", 0.0) / wk["start_equity"] * 100
        if wk_pct >= b["weekly_goal_pct"]:
            mult *= b["goal_reached_risk_mult"]
            notes.append("weekly goal reached (+%.1f%%): protect mode" % wk_pct)

    mult = max(b["min_risk_mult"], min(1.0, mult))
    return {"allow": True, "risk_mult": round(mult, 3), "notes": notes}


def after_close(state, net):
    day = state.setdefault("day", {})
    day["peak_realized"] = max(day.get("peak_realized", 0.0), day.get("realized", 0.0))
    wk = state.setdefault("week", {})
    wk["realized"] = wk.get("realized", 0.0) + net
