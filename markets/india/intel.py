"""Extra market facts for the Claude brain (India), all from Upstox with the
same read-only token: option chain (OI, PCR, max pain), FII / DII activity and
the index heavyweights. Every source is optional: a failure just leaves it out.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse

from core import http
from markets.india.market import API

INDEX_KEY = {"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "SENSEX": "BSE_INDEX|SENSEX"}


def summarize_chain(rows, spot=None):
    """PCR, max pain, biggest OI walls and fresh OI build-up from a raw option chain."""
    st = []
    for r in rows or []:
        c = (r.get("call_options") or {}).get("market_data") or {}
        p = (r.get("put_options") or {}).get("market_data") or {}
        st.append((float(r["strike_price"]), c.get("oi") or 0, p.get("oi") or 0,
                   (c.get("oi") or 0) - (c.get("prev_oi") or 0), (p.get("oi") or 0) - (p.get("prev_oi") or 0)))
        spot = spot or r.get("underlying_spot_price")
    coi, poi = sum(s[1] for s in st), sum(s[2] for s in st)
    if not coi or not poi:
        return None
    pain = min(st, key=lambda k: sum(max(0, k[0] - s[0]) * s[1] + max(0, s[0] - k[0]) * s[2] for s in st))[0]
    top = lambda i: [int(s[0]) for s in sorted(st, key=lambda s: -s[i])[:3] if s[i] > 0]
    return {"spot": spot, "pcr": round(poi / coi, 2), "max_pain": int(pain),
            "call_oi_walls": top(1), "put_oi_walls": top(2), "call_writing_today": top(3), "put_writing_today": top(4)}


def summarize_flows(fii_cash, dii_cash, fii_fut):
    """Net crores for the last 3 sessions + FII index-futures long share."""
    def cr(rows):  # the feed sends crores; plain rupees would be far above 1e7
        net = [((r.get("buy_amount") or 0), (r.get("sell_amount") or 0)) for r in rows[:3]]
        return [round((b - s) / (1e7 if b > 1e7 else 1)) for b, s in net]
    out = {}
    if fii_cash:
        out["fii_cash_net_cr_newest_first"] = cr(fii_cash)
    if dii_cash:
        out["dii_cash_net_cr_newest_first"] = cr(dii_cash)
    if fii_fut:
        lo, sh = fii_fut[0].get("total_long_contracts") or 0, fii_fut[0].get("total_short_contracts") or 0
        if lo + sh:
            out["fii_index_futures_long_pct"] = round(lo / (lo + sh) * 100, 1)
    return out or None


class Intel:
    def __init__(self, market, data_dir=None):
        self.m, self.data_dir, self._c = market, data_dir, {}

    def _cached(self, key, ttl, fn):
        at, v = self._c.get(key, (0, None))
        if time.time() - at < ttl:
            return v
        try:
            v = fn()
        except Exception as e:
            print("[intel] %s: %s" % (key, str(e)[:120]))
            v = None
        self._c[key] = (time.time(), v)
        return v

    def _get(self, path):
        return (http.get(API + path, self.m._headers(), retries=0, timeout=8) or {}).get("data")

    def chain(self, index, now):
        q = urllib.parse.quote(INDEX_KEY[index], safe="")

        def go():
            und = getattr(self.m, "underlyings", {}).get(index, {})
            exp = und.get("_live_expiry")
            if not exp:
                rows = self._get("/v2/option/contract?instrument_key=" + q) or []
                exps = sorted({r["expiry"] for r in rows if r["expiry"] > now.astimezone(self.m.tz).date().isoformat()})
                exp = exps[0] if exps else None
            if not exp:
                return None
            r = summarize_chain(self._get("/v2/option/chain?instrument_key=%s&expiry_date=%s" % (q, exp)))
            return r and dict(r, expiry=str(exp))
        return self._cached("chain " + index, 300, go)

    def flows(self):
        def go():
            seg = lambda who, t: (self._get("/v2/market/%s?data_type=%s&interval=1D" % (
                who, urllib.parse.quote(t, safe=""))) or {}).get(t)
            got = []
            for who, t in (("fii", "NSE_EQ|CASH"), ("dii", "NSE_EQ|CASH"), ("fii", "NSE_FO|INDEX_FUTURES")):
                try:
                    got.append(seg(who, t))
                except Exception as e:
                    print("[intel] %s %s: %s" % (who, t, str(e)[:100]))
                    got.append(None)
            return summarize_flows(*got)
        return self._cached("flows", 3600, go)

    def heavyweights(self, names):
        """{symbol: % change today} for the stocks that move the index."""
        def go():
            with open(os.path.join(self.data_dir, "india", "instruments.json")) as f:
                keys = json.load(f)
            want = {keys[n]: n for n in names if n in keys}
            data = self._get("/v3/market-quote/ltp?instrument_key=" + urllib.parse.quote(",".join(want), safe=",")) or {}
            out = {}
            for v in data.values():
                n = want.get(v.get("instrument_token"))
                if n and v.get("last_price") and v.get("cp"):
                    out[n] = round((v["last_price"] / v["cp"] - 1) * 100, 2)
            return out or None
        return self._cached("heavy", 120, go)
