"""Base class every market adapter fills in, plus the built-in paper broker."""

from __future__ import annotations

import datetime as dt
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_pool(name):
    """The capital pool this market belongs to (config/pools.json), or None."""
    try:
        with open(os.path.join(ROOT, "config", "pools.json")) as f:
            pools = json.load(f)
    except (FileNotFoundError, ValueError):
        return None
    for pid, pool in pools.items():
        if not pid.startswith("_") and name in pool.get("markets", []):
            return dict(pool, id=pid)
    return None


def load_config(name):
    with open(os.path.join(ROOT, "config", "markets", name + ".json")) as f:
        return json.load(f)


class Market:
    name = "base"
    currency = "USD"
    tz = dt.timezone.utc
    lot = 1
    min_qty = 1
    slippage_bps = 2.0

    def __init__(self, config=None):
        self.config = config or load_config(self.name)
        self.symbols = list(self.config["symbols"])
        self.params = dict(self.config.get("params", {}))
        self.capital = float(self.config.get("capital", 100000))
        self.pool = load_pool(self.name) if config is None else None
        if self.pool:
            self.capital = float(self.pool["capital"])
        self.broker = SimBroker(self)

    # --- calendar -------------------------------------------------------
    def session(self, now):
        """(open_dt, close_dt) of the session on now's local date, or None."""
        raise NotImplementedError

    def session_for_day(self, day):
        """(open_dt, close_dt) for a local date (used by the backtest)."""
        noon = dt.datetime.combine(day, dt.time(12, 0), tzinfo=self.tz)
        return self.session(noon)

    # --- data -----------------------------------------------------------
    def regular_hours(self, bar):
        """False for pre/post-market bars a feed may include."""
        return True

    def fetch_bars(self, symbols, now, days=5):
        """{symbol: [Bar, ...]} with at least `days` sessions of history."""
        raise NotImplementedError

    def fetch_context(self, now, days=5):
        """Index / DXY / VIX bars as {"@NAME": [Bar...]} (config "context")."""
        spec = self.config.get("context") or {}
        want = dict(spec.get("indices") or {})
        if spec.get("vix"):
            want["VIX"] = spec["vix"]
        if not want:
            return {}
        try:
            raw = self.fetch_bars(list(want.values()), now, days)
        except Exception as e:  # context is a bonus; never block trading on it
            from core import health as _h
            _h.note('data', e)
            print("[%s] context fetch failed: %s" % (self.name, e))
            return {}
        return {"@" + n: raw[c] for n, c in want.items() if raw.get(c)}

    def fetch_all(self, symbols, now, days=5):
        out = self.fetch_bars(symbols, now, days)
        out.update(self.fetch_context(now, days))
        return out

    # --- costs ----------------------------------------------------------
    def spread(self, symbol, price):
        return 0.0

    def fees(self, side, qty, price, symbol=None):
        return 0.0

    def pnl(self, symbol, side, qty, entry, exit_):
        """Gross P&L in the account currency."""
        sign = 1 if side == "long" else -1
        return (exit_ - entry) * qty * sign

    def notional(self, symbol, qty, price):
        return qty * price

    def fill_price(self, symbol, action, ref):
        """action: buy or sell. Pays half the spread plus slippage."""
        adj = self.spread(symbol, ref) / 2 + ref * self.slippage_bps / 1e4
        return ref + adj if action == "buy" else ref - adj


class SimBroker:
    """Fills paper orders locally at the reference price, adverse by half the
    modelled spread plus slippage, and charges the market's fee model."""

    manages_exits = False
    name = "sim"

    def __init__(self, market):
        self.market = market

    def open(self, symbol, side, qty, ref_price, stop, target):
        action = "buy" if side == "long" else "sell"
        px = self.market.fill_price(symbol, action, ref_price)
        return {"price": px, "fees": self.market.fees(action, qty, px, symbol), "id": None}

    def close(self, pos, ref_price):
        action = "sell" if pos["side"] == "long" else "buy"
        px = self.market.fill_price(pos["symbol"], action, ref_price)
        return {"price": px, "fees": self.market.fees(action, pos["qty"], px, pos["symbol"])}

    def sync(self, pos):
        return None
