"""Trade management after entry, shared by the live engine and the backtest
(stocks and forex; index options have their own in core/options.py):

* partial profit: at +partial_r R sell half (whole lots), stop on the rest to
  entry, so a winner can no longer become a loser;
* liquidity-sweep add: an under-water trade where the price dips beyond a
  recent swing (stops taken) and the 5-min candle closes back with a long
  wick: stop goes just beyond the sweep and size is added ONLY if the whole
  position still loses at most max_trade_risk_pct at that new stop. Once per
  trade, never plain averaging down.
"""

from __future__ import annotations

import math


def partial_check(pos, bar, p):
    """Index-free version: returns the price where half should be booked, or None."""
    if pos.get("partial_done") or not p.get("partial_r"):
        return None
    r = abs(pos["entry"] - pos["initial_stop"])
    if r <= 0:
        return None
    up = pos["side"] == "long"
    lvl = pos["entry"] + p["partial_r"] * r if up else pos["entry"] - p["partial_r"] * r
    if (up and bar.h >= lvl) or (not up and bar.l <= lvl):
        return lvl
    return None


def apply_partial(pos, lot=1, min_qty=1):
    """Marks the partial; returns qty to sell (0 = only the stop moves to entry)."""
    pos["partial_done"] = True
    up = pos["side"] == "long"
    pos["stop"] = max(pos["stop"], pos["entry"]) if up else min(pos["stop"], pos["entry"])
    half = math.floor(pos["qty"] / 2 / lot + 1e-9) * lot
    return half if half >= min_qty and half < pos["qty"] else 0


def sweep_signal(pos, bars, a):
    """(new_stop, swept_level) when the last bar is a liquidity sweep + reclaim
    against an under-water position, else None."""
    if pos.get("added") or pos.get("partial_done") or len(bars) < 14 or a <= 0:
        return None
    b = bars[-1]
    prior = bars[-13:-1]
    rng = b.h - b.l
    if rng <= 0:
        return None
    if pos["side"] == "long":
        level = min(x.l for x in prior)
        ok = b.l < level < b.c and b.c > b.o and (min(b.o, b.c) - b.l) >= 0.4 * rng and b.l > pos["stop"] \
            and b.c < pos["entry"]
        return (b.l - 0.25 * a, level) if ok else None
    level = max(x.h for x in prior)
    ok = b.h > level > b.c and b.c < b.o and (b.h - max(b.o, b.c)) >= 0.4 * rng and b.h < pos["stop"] \
        and b.c > pos["entry"]
    return (b.h + 0.25 * a, level) if ok else None


def sweep_add(market, pos, bars, a, p, equity, cash):
    """Applies the add if it fits the risk cap. Returns (qty_added, fill, fees, note) or None."""
    if not p.get("sweep_add"):
        return None
    sig = sweep_signal(pos, bars, a)
    if not sig:
        return None
    new_stop, level = sig
    sym, side = pos["symbol"], pos["side"]
    action = "buy" if side == "long" else "sell"
    px = market.fill_price(sym, action, bars[-1].c)
    cap = equity * p.get("max_trade_risk_pct", 1.0) / 100.0
    lev = p.get("leverage", 1.0)
    add = pos["qty"]
    while add >= market.min_qty:
        tot = pos["qty"] + add
        avg = (pos["entry"] * pos["qty"] + px * add) / tot
        loss = -market.pnl(sym, side, tot, avg, new_stop) + pos.get("entry_fees", 0.0) + \
            market.fees(action, add, px, sym) + market.fees("sell" if side == "long" else "buy", tot, new_stop, sym)
        if loss <= cap and market.notional(sym, add, px) / lev <= cash * 0.98:
            break
        add = math.floor((add / 2) / market.lot + 1e-9) * market.lot
    if add < market.min_qty:
        return None
    fees = market.fees(action, add, px, sym)
    tot = pos["qty"] + add
    pos["entry"] = (pos["entry"] * pos["qty"] + px * add) / tot
    pos["qty"] = tot
    pos["entry_fees"] = pos.get("entry_fees", 0.0) + fees
    pos["stop"] = pos["initial_stop"] = new_stop
    pos["added"] = True
    note = "liquidity sweep %s %.5g + reclaim: stop to %.5g, added %s" % (
        "below" if side == "long" else "above", level, new_stop, add)
    pos.setdefault("brain_notes", []).append(note)
    pos.setdefault("features", {})["sweep_add"] = add
    return add, px, fees, note
