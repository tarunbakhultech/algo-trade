"""What the rest of the world is doing: index futures, Asia, oil, gold, the dollar, bond yields.

Free Yahoo Finance quotes, some up to 15 minutes late, each with its own time. Used by the
night desk and the AI's plan as background; no rule trades on it.
"""

from __future__ import annotations

import datetime as dt
import urllib.parse

from . import http

URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=5d&interval=1d"
WATCH = (("S&P 500 futures", "ES=F"), ("Nasdaq futures", "NQ=F"), ("Nikkei 225", "^N225"), ("Hang Seng", "^HSI"), ("Crude oil", "CL=F"),
         ("Gold", "GC=F"), ("Dollar / rupee", "INR=X"), ("Dollar index", "DX-Y.NYB"), ("US 10-year yield", "^TNX"), ("US VIX", "^VIX"))


def one(item):
    name, sym = item
    d = http.get(URL % urllib.parse.quote(sym), retries=1, timeout=10)["chart"]["result"][0]
    m, closes = d["meta"], [c for c in d["indicators"]["quote"][0]["close"] if c]
    px, prev = float(m["regularMarketPrice"]), float(closes[-2])      # the last daily candle is the running one
    return {"name": name, "price": round(px, 2), "chg_pct": round((px / prev - 1) * 100, 2),
            "t": dt.datetime.fromtimestamp(m["regularMarketTime"], dt.timezone.utc).isoformat()}


def fetch(log=print):
    """The quotes that answered, in WATCH order."""
    out = []
    for item in WATCH:
        try:
            out.append(one(item))
        except Exception as e:
            log("[cues] %s: %s" % (item[0], str(e)[:100]))
    return out


def recent(store, now, hours=14):
    """For an AI prompt: the saved quotes when they are not old, else None."""
    d = store.read_json("cues.json") or {}
    if not d.get("at") or (now - dt.datetime.fromisoformat(d["at"])).total_seconds() > hours * 3600:
        return None
    return {"as_of": d["at"], "quotes": [[x["name"], x["price"], x["chg_pct"], x["t"]] for x in d["items"]]}
