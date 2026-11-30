"""Spot forex, PAPER only, on our own engine.

OANDA does not accept Indian residents, so forex runs on the local paper
engine with free Yahoo Finance quotes (EURUSD=X ...) and a modelled spread
per pair. Trades only in the liquid London + New York window (default
06:00-20:00 UTC, Monday-Friday) and is flat outside it, so there is no
overnight swap to model. Account currency USD; P&L of USD-base pairs
(USDJPY, USDCAD, USDCHF) is converted at the exit price.

See mt5_adapter.py for the optional MetaTrader 5 demo adapter.
"""

from __future__ import annotations

import datetime as dt

from core import yahoo
from core.market import Market

UTC = dt.timezone.utc


def pair(symbol):
    s = symbol.replace("=X", "")
    return s[:3], s[3:6]


class ForexMarket(Market):
    name = "forex"
    currency = "USD"
    tz = UTC
    lot = 1000          # micro lot
    min_qty = 1000
    slippage_bps = 0.2

    def session(self, now):
        d = now.astimezone(UTC).date()
        if d.weekday() >= 5:
            return None
        oh, ch = self.config.get("session_utc", [6, 20])
        return dt.datetime.combine(d, dt.time(oh), tzinfo=UTC), dt.datetime.combine(d, dt.time(ch), tzinfo=UTC)

    def pip(self, symbol):
        return 0.01 if "JPY" in symbol else 0.0001

    def spread(self, symbol, price):
        pips = self.config.get("spread_pips", {}).get(symbol, 1.5)
        return pips * self.pip(symbol)

    def pnl(self, symbol, side, qty, entry, exit_):
        base, quote = pair(symbol)
        gross = super().pnl(symbol, side, qty, entry, exit_)
        if quote == "USD":
            return gross
        if base == "USD":
            return gross / exit_
        return gross  # crosses are not in the default universe

    def notional(self, symbol, qty, price):
        base, quote = pair(symbol)
        return qty if base == "USD" else qty * price

    def fetch_bars(self, symbols, now, days=5):
        out = {}
        for s in symbols:
            try:
                out[s] = yahoo.chart(s, yahoo.range_for_days(days), "5m")
            except Exception as e:
                print("[forex] yahoo %s: %s" % (s, e))
        return out
