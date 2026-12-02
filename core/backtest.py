"""Replays the live rules (same find_signal, step_exit, sizing, risk limits and
cost model) over historical bars. Used by the weekly learning job to judge a
parameter change on data it was NOT tuned on before it goes live."""

from __future__ import annotations

import datetime as dt

from . import analysis, brain, manage
from .exits import step_exit
from .indicators import atr
from .risk import allow_entry, position_size, update_halts
from .strategy import find_signal, merged


def _days(market, bars_by_sym):
    days = set()
    for bl in bars_by_sym.values():
        for b in bl:
            days.add(b.t.astimezone(market.tz).date())
    return sorted(days)


def run(market, bars_by_sym, params, days=None, capital=None):
    if getattr(market, "options_engine", False):
        from .options import backtest as options_backtest
        return options_backtest(market, bars_by_sym, params, days, capital)
    p = merged(params)
    step = dt.timedelta(minutes=p["interval_min"])
    p = dict(p, entries_paused=False)  # the backtest still shows what the paused setup would do
    balance = capital or market.capital
    trades = []
    carry = {"week": {}, "peak_equity": balance}
    spec = market.config.get("context") or {}
    ctx_bars = {k: v for k, v in bars_by_sym.items() if k.startswith("@")}
    bars_by_sym = {k: v for k, v in bars_by_sym.items() if not k.startswith("@")}
    all_days = _days(market, bars_by_sym)
    wanted = set(days) if days else None
    for day in all_days:
        if wanted is not None and day not in wanted:
            continue
        sess = market.session_for_day(day)
        if not sess:
            continue
        open_dt, close_dt = sess
        per = {}
        times = set()
        for sym, bl in bars_by_sym.items():
            hist = [b for b in bl if b.t < open_dt and market.regular_hours(b)][-800:]
            today = [b for b in bl if open_dt <= b.t < close_dt]
            if today:
                per[sym] = (hist, today)
                times.update(b.t for b in today)
        state = {"positions": {}, "day": {"date": str(day), "start_equity": balance, "realized": 0.0, "trades": 0,
                                          "traded_symbols": [], "consecutive_losses": 0, "halted": None},
                 "week": carry["week"]}
        brain.roll_week(state, open_dt.astimezone(market.tz), balance)
        carry["peak_equity"] = max(carry["peak_equity"], balance)
        csplit = analysis.ctx_split(ctx_bars, open_dt, close_dt, market.regular_hours)
        idx = {sym: 0 for sym in per}
        for t in sorted(times):
            reads = analysis.reads_at(csplit, t, market.tz) if csplit else {}
            vmult, _ = analysis.vix_mult(reads, p)
            # exits on the bar starting at t
            for sym in list(state["positions"]):
                hist, today = per[sym]
                i = idx[sym]
                while i < len(today) and today[i].t < t:
                    i += 1
                if i >= len(today) or today[i].t != t:
                    continue
                pos = state["positions"][sym]
                if t < dt.datetime.fromisoformat(pos["opened_at"]):
                    continue
                allb = hist + today[:i + 1]
                a = atr(allb[-(p["atr_n"] + 1):], p["atr_n"])
                hit = step_exit(pos, today[i], p, a, close_dt)
                part_q = 0
                if not hit:
                    lvl = manage.partial_check(pos, today[i], p)
                    if lvl is not None:
                        part_q = manage.apply_partial(pos, market.lot, market.min_qty)
                        if part_q:
                            hit = (lvl, "partial")
                    elif p.get("sweep_add"):
                        used = sum(market.notional(s, q["qty"], q["entry"]) for s, q in state["positions"].items()) / p.get("leverage", 1.0)
                        pos["symbol"] = sym
                        manage.sweep_add(market, pos, allb, a, p, balance, balance - used)
                if hit:
                    price, reason = hit
                    action = "sell" if pos["side"] == "long" else "buy"
                    px = market.fill_price(sym, action, price)
                    q = part_q or pos["qty"]
                    efee = pos["entry_fees"] * q / pos["qty"]
                    fees = efee + market.fees(action, q, px, sym)
                    net = market.pnl(sym, pos["side"], q, pos["entry"], px) - fees
                    risk_amt = abs(market.pnl(sym, pos["side"], q, pos["entry"], pos["initial_stop"]))
                    trades.append({"symbol": sym, "side": pos["side"], "entry_time": pos["opened_at"],
                                   "exit_time": (t + step).isoformat(), "reason": reason, "pnl": net,
                                   "r": net / risk_amt if risk_amt else 0.0, "features": pos["features"]})
                    balance += net
                    state["day"]["realized"] += net
                    if part_q:
                        pos["qty"] -= q
                        pos["entry_fees"] -= efee
                        continue
                    del state["positions"][sym]
                    brain.after_close(state, net)
                    state["day"]["consecutive_losses"] = state["day"]["consecutive_losses"] + 1 if net < 0 else 0
                    update_halts(state, p)
            # entries on bars that close at t + step
            for sym, (hist, today) in per.items():
                i = idx[sym]
                while i < len(today) and today[i].t < t:
                    i += 1
                idx[sym] = i
                if i >= len(today) or today[i].t != t:
                    continue
                ok, _ = allow_entry(state, sym, p)
                if not ok:
                    continue
                reg, info = brain.symbol_regime(hist + today[:i + 1], p)
                rp = brain.regime_params(p, reg)
                if rp is None:
                    continue
                sig = find_signal(sym, today[:i + 1], hist, rp, open_dt, close_dt, market.tz,
                                  market.spread(sym, today[i].c), analysis.ctx_for(spec, sym, reads))
                if not sig:
                    continue
                dec = brain.decide(state, p, reg, trades[-20:], balance, carry["peak_equity"])
                if not dec["allow"]:
                    continue
                used = sum(market.notional(s, q["qty"], q["entry"]) for s, q in state["positions"].items()) / p.get("leverage", 1.0)
                sp = dict(rp)
                sp["risk_per_trade_pct"] = p["risk_per_trade_pct"] * dec["risk_mult"] * vmult
                qty = position_size(balance, balance - used, sig["entry"], sig["stop"], sp, market.lot, market.min_qty)
                if qty <= 0:
                    continue
                action = "buy" if sig["side"] == "long" else "sell"
                px = market.fill_price(sym, action, sig["entry"])
                shift = px - sig["entry"]
                state["positions"][sym] = {
                    "side": sig["side"], "qty": qty, "entry": px, "entry_fees": market.fees(action, qty, px, sym),
                    "stop": sig["stop"] + shift, "initial_stop": sig["stop"] + shift, "target": sig["target"] + shift,
                    "opened_at": sig["bar_time"], "features": dict(sig["features"], regime=reg, risk_mult=dec["risk_mult"], **info),
                    "trail_atr": max(rp.get("trail_atr", 0.0), p.get("base_trail_atr", 0.0)), "trail_start_r": rp.get("trail_start_r", 1.0),
                }
                state["day"]["trades"] += 1
                state["day"]["traded_symbols"].append(sym)
        carry["week"] = state["week"]
        carry["peak_equity"] = max(carry["peak_equity"], balance)
    return trades


def score(trades, min_trades=8):
    """Average R per trade, or None when there are too few trades to judge."""
    if len(trades) < min_trades:
        return None
    return sum(t["r"] for t in trades) / len(trades)
