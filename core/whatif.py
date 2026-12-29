"""After the close: "what if we had taken that trade?" (index options, paper).

Every signal the rules found is replayed on its own with ONE lot of the nearest strike, also
the ones that were skipped. Entry, stop, trailing exit and charges are the live rules; only the
limits on size and on the number of trades are left out. Next to it stands what the risk limit
allows (its own strike and lots), so the days add up to an answer: does that limit save money
or cost money?

A replay only. It changes no setting and places no trade. Option prices come from the same
model as the backtests (India VIX), so they are close to the real ones, not equal.
"""

from __future__ import annotations

import datetime as dt

from . import analysis, backtest, brain, lab, options
from .bars import completed
from .engine import effective_params
from .indicators import atr
from .strategy import find_signal

ONE_LOT = {"min_one_lot": True, "one_lot_min_mult": 0, "risk_per_trade_pct": 1e-6, "max_trade_risk_pct": 100,
           "max_position_pct": 100, "max_cost_r": 0, "deploy_pct": 0, "hedge_mode": "off"}
DAYS = 20


def live_params(market, store, state, log=print):
    """The settings that would trade now, whatever is pausing them."""
    p = dict(effective_params(market, store), news_monitor=False)
    return lab.gate(market, store, dict(state), p, log)


def _walk(market, pos, hist, day, i, p, close_dt, step):
    """From the bar after the entry to the exit: (net rupees, reason, exit time)."""
    qty, allb = pos["qty"], hist + day
    end, booked = None, 0.0
    for k in range(i + 1, len(day)):
        n = len(hist) + k + 1
        hit = options.check_bar(pos, day[k], p, atr(allb[max(0, n - p["atr_n"] - 1):n], p["atr_n"]), close_dt, market.tz, step)
        if hit and hit[1] in ("partial", "wait"):
            sold = options.after_partial(pos, p, hit[0], hit[1])      # one lot: only the stop moves
            if sold:
                px, fees = options.exit_cost(market, pos, sold, hit[0], hit[2], day[k].t + step)
                paid = pos["entry_fees"] * sold / qty
                booked += (px - pos["entry"]) * sold - fees - paid
                qty, pos["entry_fees"] = qty - sold, pos["entry_fees"] - paid
            continue
        end = (hit or (options.prem_now(pos, day[k].c, day[k].t + step, market.tz), "eod", day[k].c)) + (day[k].t + step,)
        if hit:
            break
    if end is None:
        return None
    px, fees = options.exit_cost(market, pos, qty, end[0], end[2], end[3])
    return booked + (px - pos["entry"]) * qty - fees - pos["entry_fees"], end[1], end[3]


def replay_day(market, bars, p, day, decisions=()):
    """Every signal of one finished session, oldest first."""
    open_dt, close_dt = market.session_for_day(day)
    step, spec = dt.timedelta(minutes=p["interval_min"]), market.config.get("context") or {}
    csplit = analysis.ctx_split({k: v for k, v in bars.items() if k.startswith("@")}, open_dt, close_dt)
    said = {(d["symbol"], d["t"]): d for d in decisions}
    out = []
    for sym in market.symbols:
        hist = [b for b in bars.get(sym, []) if b.t < open_dt][-800:]
        td = [b for b in bars.get(sym, []) if open_dt <= b.t < close_dt]
        for i in range(len(td)):
            reg, _ = brain.symbol_regime(hist + td[:i + 1], p)
            rp = brain.regime_params(p, reg)
            if rp is None:
                continue
            reads = analysis.reads_at(csplit, td[i].t, market.tz)
            sig = find_signal(sym, td[:i + 1], hist, rp, open_dt, close_dt, market.tz, 0.0, analysis.ctx_for(spec, sym, reads))
            if not sig:
                continue
            when, iv, cap = td[i].t + step, options.iv_at(reads, market.underlyings[sym]), market.capital
            order, _ = options.plan_trade(market, sym, sig, when, iv, cap, cap, dict(p, **ONE_LOT), 1.0)
            if not order:
                continue
            real, _ = options.plan_trade(market, sym, sig, when, iv, cap, cap, p, 1.0)
            pos, own = (o and options._new_position(market, sym, sig, o, reg, None, {"risk_mult": 1.0, "notes": []}, p, when.isoformat(), {})
                        for o in (order, real))
            end = _walk(market, pos, hist, td, i, p, close_dt, step)
            allowed = own and _walk(market, own, hist, td, i, p, close_dt, step)
            if not end:
                continue
            d = said.pop((sym, sig["bar_time"]), None)
            out.append({"t": sig["bar_time"], "symbol": sym, "side": sig["side"], "setup": (sig.get("features") or {}).get("setup"),
                        "option": pos["option_name"], "risk": round(order["est_loss"]), "fits": bool(allowed), "rule_pnl": round(allowed[0]) if allowed else None, "pnl": round(end[0]),
                        "r": round(end[0] / order["est_loss"], 2) if order["est_loss"] > 0 else None, "exit": end[1],
                        "exit_t": end[2].isoformat(), "taken": bool(d and d["decision"] == "TRADE"), "why": d["why"] if d else None})
    for (sym, t), d in said.items():           # seen live, not found again on the final candles
        out.append({"t": t, "symbol": sym, "side": d["side"], "setup": d["setup"], "taken": d["decision"] == "TRADE", "why": d["why"], "pnl": None})
    out.sort(key=lambda x: dt.datetime.fromisoformat(x["t"]))
    for flag, value in (("counts", "pnl"), ("allowed", "rule_pnl")):
        seen = set()
        for x in out:                           # the rules trade each index once a day: only the first one counts
            x[flag] = x.get(value) is not None and x["symbol"] not in seen
            if x[flag]:
                seen.add(x["symbol"])
    return out


def total(rows):
    """all: the first signal of each index and day with one lot. rules: the first one the risk limit allows."""
    part = lambda xs: {"n": len(xs), "won": sum(x > 0 for x in xs), "pnl": sum(xs)}
    return {"all": part([x["pnl"] for x in rows if x["counts"]]), "rules": part([x["rule_pnl"] for x in rows if x["allowed"]])}


def run(market, store, now, days=DAYS, log=print):
    """The newest finished session in detail, and the totals of the last `days` sessions."""
    state = store.read_json("state.json", {}) or {}
    p = live_params(market, store, state, log)
    bars = {s: completed(b, now, p["interval_min"]) for s, b in market.fetch_all(market.symbols, now, days=days * 2 + 12).items()}
    done = [d for d in backtest._days(market, bars) if market.session_for_day(d) and market.session_for_day(d)[1] <= now][-days:]
    if not done:
        raise RuntimeError("no finished session in the candles")
    today = state.get("day") or {}
    rows, last, logged = [], [], today.get("date") == done[-1].isoformat()
    for d in done:
        last = replay_day(market, bars, p, d, (today.get("decisions") or []) if today.get("date") == d.isoformat() else ())
        rows += last
    return {"at": now.isoformat(timespec="seconds"), "date": done[-1].isoformat(), "from": done[0].isoformat(), "sessions": len(done),
            "rules": p.get("lab_active") or p["setup"], "logged": logged, "real_pnl": round(today.get("realized", 0)) if logged else None,
            "rows": sorted(sorted(last, key=lambda x: not (x["counts"] or x["allowed"] or x["why"]))[:10], key=lambda x: dt.datetime.fromisoformat(x["t"])), "day": total(last), "total": total(rows)}
