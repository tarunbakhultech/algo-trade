"""Risk manager (trader-risk + trader-budget, generalised): sizes every position
to a fixed fraction of equity and blocks anything over the limits."""

from __future__ import annotations

import math


def position_size(equity, cash, entry, stop, p, lot=1, min_qty=1):
    per_unit = abs(entry - stop)
    if per_unit <= 0 or entry <= 0:
        return 0
    risk_amt = equity * p["risk_per_trade_pct"] / 100.0
    qty = risk_amt / per_unit
    notional_cap = equity * p["max_position_pct"] / 100.0 * p.get("leverage", 1.0)
    qty = min(qty, notional_cap / entry)
    # cash = free margin (balance minus margin already used); leverage multiplies it
    qty = min(qty, max(0.0, cash) * 0.98 * p.get("leverage", 1.0) / entry)
    qty = math.floor(qty / lot + 1e-9) * lot
    return qty if qty >= min_qty else 0


def allow_entry(state, symbol, p):
    """Returns (ok, reason)."""
    day = state["day"]
    if p.get("entries_paused"):
        return False, "paused: " + p.get("pause_why", "watch only")
    if day.get("halted"):
        return False, "halted: " + day["halted"]
    if symbol in state["positions"]:
        return False, "already in position"
    if symbol in day.get("traded_symbols", []):
        return False, "already traded today"
    if len(state["positions"]) >= p["max_open_positions"]:
        return False, "max open positions"
    if day.get("trades", 0) >= p["max_trades_per_day"]:
        return False, "max trades per day"
    return True, ""


def update_halts(state, p):
    day = state["day"]
    start = day.get("start_equity") or 1
    if day.get("realized", 0) <= -start * p["daily_loss_limit_pct"] / 100.0:
        day["halted"] = "daily loss limit"
    elif day.get("consecutive_losses", 0) >= p["max_consecutive_losses"]:
        day["halted"] = "%d losses in a row" % day["consecutive_losses"]


def note_decision(state, sym, sig, decision, why):
    """Last 40 signals of the day with what the bot did and why (for the dashboard)."""
    f = sig.get("features") or {}
    log = state["day"].setdefault("decisions", [])
    log.append({"t": sig.get("bar_time"), "symbol": sym, "side": sig.get("side"),
                "setup": f.get("setup"), "score": f.get("score"), "candle": f.get("candle"),
                "structure": f.get("structure"), "decision": decision, "why": why})
    del log[:-40]
