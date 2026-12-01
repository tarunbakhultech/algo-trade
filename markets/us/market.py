"""US stocks, intraday, PAPER only.

With ALPACA_API_KEY / ALPACA_API_SECRET set and working, orders go to the
Alpaca PAPER account (paper-api.alpaca.markets) as bracket orders, so the
stop and target sit on Alpaca's servers and fire in real time between our
runs. Market data comes from Alpaca's free IEX feed and the session times
(holidays, early closes) from Alpaca's calendar.

Without working keys it falls back to Yahoo data and the local SimBroker.
The live endpoint (api.alpaca.markets) is refused by design.
"""

from __future__ import annotations

import datetime as dt
import os
import time

from core import http, yahoo
from core.bars import Bar, parse_ts, sort_dedupe
from core.market import Market, SimBroker

try:
    from zoneinfo import ZoneInfo
    NY = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    NY = dt.timezone(dt.timedelta(hours=-5))

PAPER = "https://paper-api.alpaca.markets"
DATA = "https://data.alpaca.markets"


class AlpacaPaper:
    def __init__(self, key, secret, base=PAPER):
        if "paper-api" not in base:
            raise ValueError("refusing a non-paper Alpaca endpoint: %s" % base)
        self.base = base
        self.h = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}

    def get(self, path, base=None, **kw):
        return http.get((base or self.base) + path, self.h, **kw)

    def req(self, method, path, body=None):
        return http.request(method, self.base + path, self.h, body, retries=1)

    def account(self):
        return self.get("/v2/account", retries=0)


class AlpacaBroker:
    """Bracket orders on the Alpaca paper account."""

    manages_exits = True
    name = "alpaca-paper"

    def __init__(self, api, market):
        self.api = api
        self.market = market

    def _wait_fill(self, oid, secs=20):
        o = None
        for _ in range(secs):
            o = self.api.get("/v2/orders/%s?nested=true" % oid)
            if o.get("status") == "filled":
                return o
            if o.get("status") in ("canceled", "expired", "rejected"):
                return o
            time.sleep(1)
        return o

    @staticmethod
    def _px(x):
        return round(x, 2) if x >= 1 else round(x, 4)

    def open(self, symbol, side, qty, ref_price, stop, target):
        body = {
            "symbol": symbol, "qty": str(int(qty)), "side": "buy" if side == "long" else "sell",
            "type": "market", "time_in_force": "day", "order_class": "bracket",
            "take_profit": {"limit_price": str(self._px(target))},
            "stop_loss": {"stop_price": str(self._px(stop))},
        }
        try:
            o = self.api.req("POST", "/v2/orders", body)
        except http.HTTPError as e:
            print("[us] order rejected %s: %s" % (symbol, e))
            return None
        o = self._wait_fill(o["id"])
        if not o or o.get("status") != "filled":
            try:
                self.api.req("DELETE", "/v2/orders/%s" % o["id"])
            except Exception:
                pass
            print("[us] %s not filled (%s), cancelled" % (symbol, o and o.get("status")))
            return None
        px = float(o["filled_avg_price"])
        return {"price": px, "fees": self.market.fees("buy" if side == "long" else "sell", qty, px), "id": o["id"]}

    def sync(self, pos):
        o = self.api.get("/v2/orders/%s?nested=true" % pos["broker_order_id"])
        for leg in o.get("legs") or []:
            if leg.get("status") == "filled":
                px = float(leg["filled_avg_price"])
                reason = "target" if leg.get("type") == "limit" else "stop"
                action = "sell" if pos["side"] == "long" else "buy"
                return {"price": px, "reason": reason, "time": leg.get("filled_at"),
                        "fees": self.market.fees(action, pos["qty"], px)}
        return None

    def close(self, pos, ref_price):
        o = self.api.get("/v2/orders/%s?nested=true" % pos["broker_order_id"])
        for leg in o.get("legs") or []:
            if leg.get("status") in ("new", "accepted", "held", "pending_new", "partially_filled"):
                try:
                    self.api.req("DELETE", "/v2/orders/%s" % leg["id"])
                except Exception:
                    pass
        time.sleep(1)
        done = self.sync(pos)  # a leg may have filled meanwhile
        if done:
            return done
        c = self.api.req("DELETE", "/v2/positions/%s" % pos["symbol"])
        f = self._wait_fill(c["id"]) if c and c.get("id") else None
        px = float(f["filled_avg_price"]) if f and f.get("filled_avg_price") else ref_price
        action = "sell" if pos["side"] == "long" else "buy"
        return {"price": px, "fees": self.market.fees(action, pos["qty"], px)}


class USMarket(Market):
    name = "us"
    currency = "USD"
    tz = NY
    slippage_bps = 2.0

    def __init__(self, config=None, use_alpaca=None):
        super().__init__(config)
        key, secret = os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", "")
        self.api = None
        self._cal = {}
        if use_alpaca is not False and key and secret:
            api = AlpacaPaper(key, secret)
            try:
                api.account()
                self.api = api
                self.broker = AlpacaBroker(api, self)
            except Exception as e:
                print("[us] Alpaca paper keys not usable (%s); using Yahoo data + local paper engine" % e)
        if self.api is None:
            self.broker = SimBroker(self)

    def session(self, now):
        d = now.astimezone(NY).date()
        if d.weekday() >= 5:
            return None
        if self.api is not None:
            if d not in self._cal:
                try:
                    rows = self.api.get("/v2/calendar?start=%s&end=%s" % (d, d))
                    self._cal[d] = rows[0] if rows and rows[0]["date"] == d.isoformat() else None
                except Exception:
                    self._cal[d] = {"open": "09:30", "close": "16:00"}
            row = self._cal[d]
            if not row:
                return None
            oh, om = map(int, row["open"].split(":"))
            ch, cm = map(int, row["close"].split(":"))
        else:
            if d.isoformat() in set(self.config.get("holidays", [])):
                return None
            oh, om, ch, cm = 9, 30, 16, 0
        return (dt.datetime.combine(d, dt.time(oh, om), tzinfo=NY), dt.datetime.combine(d, dt.time(ch, cm), tzinfo=NY))

    def fees(self, side, qty, price, symbol=None):
        if side != "sell":
            return 0.0
        return qty * price * 0.0000278 + min(8.30, qty * 0.000166)  # SEC fee + FINRA TAF

    def spread(self, symbol, price):
        return max(0.01, price * 0.0001)

    def regular_hours(self, bar):
        t = bar.t.astimezone(NY).time()
        return dt.time(9, 30) <= t < dt.time(16, 0)

    def fetch_bars(self, symbols, now, days=5):
        idx = [s for s in symbols if s.startswith("^")]  # ^VIX etc. only on Yahoo
        if idx and self.api is not None:
            out = self.fetch_bars([s for s in symbols if s not in idx], now, days) if len(idx) < len(symbols) else {}
            for s in idx:
                try:
                    out[s] = yahoo.chart(s, yahoo.range_for_days(days), "5m")
                except Exception as e:
                    print("[us] yahoo %s: %s" % (s, e))
            return out
        if self.api is None:
            out = {}
            for s in symbols:
                try:
                    out[s] = yahoo.chart(s, yahoo.range_for_days(days), "5m")
                except Exception as e:
                    print("[us] yahoo %s: %s" % (s, e))
            return out
        start = (now - dt.timedelta(days=int(days * 1.6) + 4)).astimezone(dt.timezone.utc)
        out = {}
        token = None
        while True:
            q = "/v2/stocks/bars?symbols=%s&timeframe=5Min&start=%s&limit=10000&feed=iex&adjustment=raw" % (
                ",".join(symbols), start.strftime("%Y-%m-%dT%H:%M:%SZ"))
            if token:
                q += "&page_token=" + token
            js = self.api.get(q, base=DATA)
            for s, rows in (js.get("bars") or {}).items():
                out.setdefault(s, []).extend(
                    Bar(parse_ts(r["t"]), r["o"], r["h"], r["l"], r["c"], r.get("v", 0)) for r in rows)
            token = js.get("next_page_token")
            if not token:
                break
        return {s: sort_dedupe(b) for s, b in out.items()}
