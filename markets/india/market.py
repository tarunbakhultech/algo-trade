"""NSE cash equities, intraday, PAPER only.

Data: Upstox API (v3 historical + intraday candles) with your access token
(UPSTOX_ACCESS_TOKEN). Orders are never sent to Upstox: fills are simulated
by core.market.SimBroker on the live Upstox candles, with Upstox's intraday
charges modelled. Session 09:15-15:30 IST; NSE holidays from the config list,
and a day with no candles is treated as closed.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.parse

from core import health, http
from core.bars import Bar, parse_ts, sort_dedupe
from core.market import Market

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
API = "https://api.upstox.com"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"


class IndiaMarket(Market):
    name = "india"
    currency = "INR"
    tz = IST
    slippage_bps = 3.0

    def __init__(self, config=None, cache_dir=None, token=None):
        super().__init__(config)
        self.token = token if token is not None else os.environ.get("UPSTOX_ACCESS_TOKEN", "")
        self.cache_dir = cache_dir
        self._keys = None
        self._hist = {}
        self.holidays = set(self.config.get("holidays", []))

    # --- calendar -------------------------------------------------------
    def session(self, now):
        d = now.astimezone(IST).date()
        if d.weekday() >= 5 or d.isoformat() in self.holidays:
            return None
        o = dt.datetime.combine(d, dt.time(9, 15), tzinfo=IST)
        c = dt.datetime.combine(d, dt.time(15, 30), tzinfo=IST)
        return o, c

    # --- costs (Upstox intraday equity, approx.) -------------------------
    def spread(self, symbol, price):
        return price * 0.0002  # ~2 bps for NIFTY 50 names

    def fees(self, side, qty, price, symbol=None):
        value = qty * price
        brokerage = min(20.0, value * 0.001)
        exch = value * 0.0000297
        sebi = value * 0.000001
        stt = value * 0.00025 if side == "sell" else 0.0
        stamp = value * 0.00003 if side == "buy" else 0.0
        gst = 0.18 * (brokerage + exch + sebi)
        return brokerage + exch + sebi + stt + stamp + gst

    # --- data -----------------------------------------------------------
    def _headers(self):
        h = {"Accept": "application/json"}
        if self.token:
            h["Authorization"] = "Bearer " + self.token
        return h

    def instrument_keys(self):
        if self._keys is not None:
            return self._keys
        cache = os.path.join(self.cache_dir, "instruments.json") if self.cache_dir else None
        keys = {}
        if cache and os.path.exists(cache):
            with open(cache) as f:
                keys = json.load(f)
        missing = [s for s in self.symbols if s not in keys]
        if missing:
            rows = json.loads(http.get(INSTRUMENTS_URL, raw=True))
            for r in rows:
                if r.get("segment") == "NSE_EQ" and r.get("instrument_type") in ("EQ", None):
                    sym = r.get("trading_symbol")
                    if sym in self.symbols:
                        keys[sym] = r["instrument_key"]
            if cache:
                with open(cache, "w") as f:
                    json.dump(keys, f, indent=1, sort_keys=True)
        self._keys = keys
        return keys

    @staticmethod
    def _parse(candles):
        out = []
        for c in candles or []:
            out.append(Bar(parse_ts(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5] or 0)))
        return out

    def fetch_minutes(self, sym, now, minutes, days):
        """Candles of another size for one symbol (the night desk's 3-minute chart)."""
        key = urllib.parse.quote(self.instrument_keys().get(sym) or sym, safe="")
        d = now.astimezone(IST).date()
        path = "%d/%s/%s" % (minutes, d.isoformat(), (d - dt.timedelta(days=int(days * 1.6) + 4)).isoformat())
        out = []
        for url in ("%s/v3/historical-candle/%s/minutes/%s" % (API, key, path),
                    "%s/v3/historical-candle/intraday/%s/minutes/%d" % (API, key, minutes)):
            out += self._parse((http.get(url, self._headers()) or {}).get("data", {}).get("candles"))
        return sort_dedupe(out)

    def fetch_bars(self, symbols, now, days=5):
        keys = self.instrument_keys()
        today = now.astimezone(IST).date()
        to_d = today - dt.timedelta(days=1)
        from_d = today - dt.timedelta(days=int(days * 1.6) + 4)
        def one(sym):
            k = keys.get(sym) or (sym if "|" in sym else None)  # "NSE_INDEX|Nifty 50" etc. are keys already
            if not k:
                return None
            ek = urllib.parse.quote(k, safe="")
            bars = []
            ck = (sym, to_d, from_d)
            if ck in self._hist:
                bars += self._hist[ck]
                hi = from_d - dt.timedelta(days=1)  # history already cached for this run
            else:
                hi = to_d
            while hi >= from_d:  # Upstox allows at most ~1 month per request for minute candles
                lo = max(from_d, hi - dt.timedelta(days=27))
                try:
                    url = "%s/v3/historical-candle/%s/minutes/5/%s/%s" % (API, ek, hi.isoformat(), lo.isoformat())
                    bars += self._parse((http.get(url, self._headers()) or {}).get("data", {}).get("candles"))
                except Exception as e:
                    print("[india] history %s: %s" % (sym, e))
                    health.note("upstox", e)
                hi = lo - dt.timedelta(days=1)
            if ck not in self._hist:
                self._hist[ck] = list(bars)
            try:
                url = "%s/v3/historical-candle/intraday/%s/minutes/5" % (API, ek)
                bars += self._parse((http.get(url, self._headers()) or {}).get("data", {}).get("candles"))
            except Exception as e:
                print("[india] intraday %s: %s" % (sym, e))
                health.note("upstox", e)
            return sort_dedupe(bars) if bars else None
        out = {}
        for sym, res in http.pmap(one, symbols, workers=6):
            if isinstance(res, Exception):
                health.note("upstox", res)
            elif res:
                out[sym] = res
        return out
