"""Live shadow testing: every one of the 10 Lab strategies is followed LIVE on
every symbol with VIRTUAL trades (no money), in R (1R = the planned stop
distance), after estimated costs. This answers "does it work in today's real
market?" and feeds the gate: a strategy that does well live can go on
probation even if the long backtest is unsure. Index options markets are
shadowed on the index itself.
"""

from __future__ import annotations

import datetime as dt

from . import analysis
from .exits import step_exit
from .indicators import atr
from .strategy import find_signal


def _cost_r(market, sym, entry, dist, p=None, when=None, reads=None):
    if dist <= 0:
        return 0.0
    if getattr(market, "options_engine", False) and (p or {}).get("shadow_real_cost"):
        from .options import iv_at, round_trip_cost_r
        return round_trip_cost_r(market, sym, entry, dist, when, iv_at(reads, market.underlyings[sym]))
    if getattr(market, "options_engine", False):
        return 0.08  # option spread + charges, roughly 0.08R per round trip
    qty = max(1.0, round(100000.0 / entry))
    fees = market.fees("buy", qty, entry, sym) + market.fees("sell", qty, entry, sym)
    slip = market.spread(sym, entry) + 2 * entry * market.slippage_bps / 1e4
    return (fees / qty + slip) / dist


def update(market, store, state, split, p, csplit, spec, open_dt, close_dt, now, log=print):
    from .lab import candidates, label
    sh = state.setdefault("shadow", {"open": {}, "last_bar": None})
    if sh.get("date") != open_dt.date().isoformat():
        sh.update(date=open_dt.date().isoformat(), open={}, last_bar=None)
    step = dt.timedelta(minutes=p["interval_min"])
    last = dt.datetime.fromisoformat(sh["last_bar"]) if sh.get("last_bar") else None
    cands = [(label(c), dict(p, **c, entries_paused=False)) for c in candidates(p)]
    newest = None
    for sym, (day, hist) in split.items():
        if not day:
            continue
        idxs = [j for j, b in enumerate(day) if last is None or b.t + step > last]
        if last is None:
            idxs = idxs[-3:]
        for j in idxs:
            b = day[j]
            newest = max(newest or b.t, b.t)
            allb = hist + day[:j + 1]
            a = atr(allb[-(p["atr_n"] + 1):], p["atr_n"])
            for key in [k for k in sh["open"] if k.endswith("|" + sym)]:
                pos = sh["open"][key]
                if b.t + step <= dt.datetime.fromisoformat(pos["opened_at"]):
                    continue
                hit = step_exit(pos, b, p, a, close_dt)
                if hit:
                    px, why = hit
                    dist = abs(pos["entry"] - pos["initial_stop"])
                    sign = 1 if pos["side"] == "long" else -1
                    r = (px - pos["entry"]) * sign / dist - pos["cost_r"] if dist else 0.0
                    store.append("shadow.jsonl", {"date": sh["date"], "t": (b.t + step).isoformat(),
                                                  "strategy": pos["strategy"], "symbol": sym, "side": pos["side"],
                                                  "r": round(r, 3), "reason": why})
                    del sh["open"][key]
            if b.t + step >= close_dt - dt.timedelta(minutes=p.get("no_entries_last_min", 60)):
                continue
            reads = analysis.reads_at(csplit, b.t, market.tz) if csplit else {}
            ctx = analysis.ctx_for(spec, sym, reads) if csplit else None
            spread = market.spread(sym, b.c)
            for name, cp in cands:
                key = name + "|" + sym
                if key in sh["open"]:
                    continue
                try:
                    sig = find_signal(sym, day[:j + 1], hist, cp, open_dt, close_dt, market.tz, spread, ctx)
                except Exception:
                    sig = None
                if not sig:
                    continue
                dist = abs(sig["entry"] - sig["stop"])
                sh["open"][key] = {"strategy": name, "side": sig["side"], "entry": sig["entry"], "stop": sig["stop"],
                                   "initial_stop": sig["stop"], "target": sig["target"], "opened_at": sig["bar_time"],
                                   "cost_r": round(_cost_r(market, sym, sig["entry"], dist, p, b.t + step, reads), 4),
                                   "trail_atr": 0.0}
    if newest is not None:
        sh["last_bar"] = (newest + step).isoformat()


def stats(store, days=10):
    rows = store.read_lines("shadow.jsonl")
    if not rows:
        return {}
    keep = set(sorted({r["date"] for r in rows})[-days:])
    out = {}
    for r in rows:
        if r["date"] not in keep:
            continue
        s = out.setdefault(r["strategy"], {"trades": 0, "wins": 0, "sum_r": 0.0, "gw": 0.0, "gl": 0.0, "today_r": 0.0})
        s["trades"] += 1
        s["wins"] += r["r"] > 0
        s["sum_r"] += r["r"]
        s["gw" if r["r"] > 0 else "gl"] += abs(r["r"])
        if r["date"] == max(keep):
            s["today_r"] += r["r"]
    for s in out.values():
        s["win_rate"] = round(s["wins"] / s["trades"] * 100, 1)
        s["avg_r"] = round(s["sum_r"] / s["trades"], 3)
        s["pf"] = round(s["gw"] / s["gl"], 2) if s["gl"] else (99.0 if s["gw"] else 0.0)
        s["sum_r"] = round(s["sum_r"], 2)
        s["today_r"] = round(s["today_r"], 2)
    return out
