"""India index options (NIFTY, BANKNIFTY, SENSEX), PAPER only.

Index candles, option contracts (expiries, lot sizes, strikes) and option
prices come from Upstox with your access token. Orders are never sent:
fills are simulated at the live option price (or the model when no quote),
with Upstox's F&O option charges. See core/options.py for the rules.
"""

from __future__ import annotations

import datetime as dt
import urllib.parse

from core import http
from markets.india.market import API, IndiaMarket


class IndexOptionsMarket(IndiaMarket):
    name = "indexopt"
    slippage_bps = 30.0          # ~0.3% of premium each way (bid/ask + impact on ATM weeklies)
    options_engine = True

    def __init__(self, config=None, cache_dir=None, token=None):
        super().__init__(config, cache_dir, token)
        self.underlyings = self.config["underlyings"]
        self._contracts = {}
        self._quotes = {}

    # symbols are index names; Upstox wants their instrument keys
    def instrument_keys(self):
        return {n: u["key"] for n, u in self.underlyings.items()}

    def spread(self, symbol, price):
        return 0.0

    def fees(self, side, qty, price, symbol=None):
        """Upstox F&O options (approx.): Rs 20/order, STT 0.1% of premium on sell,
        exchange 0.03503%, SEBI, stamp 0.003% on buy, 18% GST."""
        value = qty * price
        brokerage = 20.0 if value > 0 else 0.0
        exch = value * 0.0003503
        sebi = value * 0.000001
        stt = value * 0.001 if side == "sell" else 0.0
        stamp = value * 0.00003 if side == "buy" else 0.0
        gst = 0.18 * (brokerage + exch + sebi)
        return brokerage + exch + sebi + stt + stamp + gst

    def fill_price(self, symbol, action, ref):
        adj = max(0.05, ref * self.slippage_bps / 1e4)
        return ref + adj if action == "buy" else max(0.05, ref - adj)

    def fetch_all(self, symbols, now, days=5):
        out = self.fetch_bars(symbols, now, days)
        ctx = self.config.get("context") or {}
        for n in (ctx.get("indices") or {}):
            if n in out:
                out["@" + n] = out[n]
        if ctx.get("vix"):
            v = self.fetch_bars([ctx["vix"]], now, days).get(ctx["vix"])
            if v:
                out["@VIX"] = v
        return out

    def fetch_bars(self, symbols, now, days=5):
        keys = self.instrument_keys()
        raw = super().fetch_bars([keys.get(s, s) for s in symbols], now, days)
        back = {v: k for k, v in keys.items()}
        return {back.get(k, k): v for k, v in raw.items()}

    # --- live option data ------------------------------------------------
    def _get(self, path):
        return (http.get(API + path, self._headers(), retries=1, timeout=10) or {}).get("data")

    def contracts(self, sym):
        if sym not in self._contracts:
            rows = []
            try:
                rows = self._get("/v2/option/contract?instrument_key=" +
                                 urllib.parse.quote(self.underlyings[sym]["key"], safe="")) or []
            except Exception as e:
                from core import health as _h
                _h.note('upstox', e)
                print("[indexopt] contracts %s: %s" % (sym, e))
            self._contracts[sym] = rows
            today = dt.datetime.now(self.tz).date()
            exps = sorted({r["expiry"] for r in rows if r.get("expiry") and r["expiry"] > today.isoformat()})
            if exps:
                self.underlyings[sym]["_live_expiry"] = dt.date.fromisoformat(exps[0])
                lots = [r.get("lot_size") for r in rows if r.get("expiry") == exps[0] and r.get("lot_size")]
                if lots:
                    self.underlyings[sym]["_live_lot"] = int(lots[0])
        return self._contracts[sym]

    def option_quote(self, sym, kind, strike, expiry):
        rows = self.contracts(sym)
        e = expiry.isoformat() if hasattr(expiry, "isoformat") else expiry
        row = next((r for r in rows if r.get("expiry") == e and r.get("instrument_type") == kind
                    and abs(float(r.get("strike_price", 0)) - strike) < 1e-6), None)
        if not row:
            return None
        ltp = self._ltp(row["instrument_key"])
        return {"ltp": ltp, "key": row["instrument_key"], "lot": row.get("lot_size")} if ltp else None

    def _ltp(self, key):
        try:
            data = self._get("/v3/market-quote/ltp?instrument_key=" + urllib.parse.quote(key, safe="")) or {}
            for v in data.values():
                if v.get("last_price"):
                    return float(v["last_price"])
        except Exception as e:
            from core import health as _h
            _h.note('upstox', e)
            print("[indexopt] ltp: %s" % e)
        return None

    def option_ltp(self, pos):
        k = (pos.get("option") or {}).get("key")
        return self._ltp(k) if k else None

    def index_ltp(self):
        out = {}
        for n, u in self.underlyings.items():
            out[n] = self._ltp(u["key"])
        return out
