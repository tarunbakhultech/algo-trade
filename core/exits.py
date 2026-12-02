"""Exit rules (trader-exit, generalised): hard stop, target, optional trailing
stop, max holding time and end-of-session flatten. Walks completed bars so a
run that wakes up late still exits where the price really went.

Inside one bar we cannot know whether the high or the low came first, so when
both stop and target are touched we assume the STOP hit first (conservative).
A bar that opens beyond the stop fills at the open (gap), never at the stop.
"""

from __future__ import annotations

import datetime as dt


def step_exit(pos, bar, p, atr_val, close_dt):
    """pos: dict with side, entry, stop, target, opened_at (iso). Mutates
    pos['stop'] for trailing. Returns (price, reason) or None."""
    step = dt.timedelta(minutes=p["interval_min"])
    long = pos["side"] == "long"
    stop, target = pos["stop"], pos["target"]
    if long:
        if bar.o <= stop:
            return bar.o, "stop"
        if bar.l <= stop:
            return stop, "stop"
        if bar.o >= target:
            return bar.o, "target"
        if bar.h >= target:
            return target, "target"
    else:
        if bar.o >= stop:
            return bar.o, "stop"
        if bar.h >= stop:
            return stop, "stop"
        if bar.o <= target:
            return bar.o, "target"
        if bar.l <= target:
            return target, "target"

    end = bar.t + step
    if end >= close_dt - dt.timedelta(minutes=p["flatten_last_min"]):
        return bar.c, "eod"
    opened = dt.datetime.fromisoformat(pos["opened_at"])
    if (end - opened).total_seconds() / 60 >= p["max_hold_minutes"]:
        return bar.c, "time"

    # profit lock: once the trade has run be_r x R in our favour, the stop goes
    # to entry (+ a small cushion for costs), so a good trade cannot turn into a loss
    be = p.get("be_r", 0)
    if be > 0:
        r = abs(pos["entry"] - pos["initial_stop"])
        cush = r * p.get("be_cushion_r", 0.1)
        if long and bar.h - pos["entry"] >= be * r:
            pos["stop"] = max(pos["stop"], pos["entry"] + cush)
        elif not long and pos["entry"] - bar.l >= be * r:
            pos["stop"] = min(pos["stop"], pos["entry"] - cush)

    trail = pos.get("trail_atr", p.get("trail_atr", 0))
    start_r = pos.get("trail_start_r", p.get("trail_start_r", 1.0))
    if trail > 0 and atr_val > 0:
        r = abs(pos["entry"] - pos["initial_stop"])
        if long and bar.c - pos["entry"] >= start_r * r:
            pos["stop"] = max(pos["stop"], bar.c - trail * atr_val)
        elif not long and pos["entry"] - bar.c >= start_r * r:
            pos["stop"] = min(pos["stop"], bar.c + trail * atr_val)
    return None
