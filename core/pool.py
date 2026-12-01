"""Shared capital pool (config/pools.json): e.g. India stocks + index options
use ONE paper capital. Each market keeps its own journal, but sizes trades on
the pool: pool equity = capital + P&L of every member, free cash = pool equity
minus margin/premium in use by every member. Whoever finds a setup first gets
the free money."""

from __future__ import annotations

import json
import os

from .market import ROOT


def _leverage(name):
    try:
        with open(os.path.join(ROOT, "config", "markets", name + ".json")) as f:
            return float(json.load(f).get("params", {}).get("leverage", 1.0) or 1.0)
    except Exception:
        return 1.0


def used_by(state, leverage=1.0):
    """Cash tied up by a market's open positions (options: premium; stocks: margin)."""
    tot = 0.0
    for pos in (state or {}).get("positions", {}).values():
        if pos.get("option"):
            tot += pos["entry"] * pos["qty"]
        else:
            tot += pos["entry"] * pos["qty"] / leverage
    return tot


def others(market, store):
    """(P&L, cash in use) of the OTHER members of this market's pool."""
    if not getattr(market, "pool", None):
        return 0.0, 0.0
    root = os.path.dirname(store.dir)
    pnl = used = 0.0
    for name in market.pool["markets"]:
        if name == market.name:
            continue
        try:
            with open(os.path.join(root, name, "state.json")) as f:
                st = json.load(f)
        except (FileNotFoundError, ValueError):
            continue
        cap = st.get("capital", market.capital)
        pnl += st.get("equity", st.get("balance", cap)) - cap
        used += used_by(st, _leverage(name))
    return pnl, used
