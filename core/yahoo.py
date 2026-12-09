"""Yahoo Finance chart JSON (free, unofficial). Same source the original
day-trader-skill uses. Used for forex and as the US fallback feed."""

from __future__ import annotations

import urllib.parse

from . import http
from .bars import Bar, parse_ts, sort_dedupe

HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")


def chart(symbol, range_="5d", interval="5m"):
    q = "/v8/finance/chart/%s?range=%s&interval=%s&includePrePost=false" % (
        urllib.parse.quote(symbol, safe=""), range_, interval)
    last = None
    for host in HOSTS:
        try:
            return parse(http.get(host + q, retries=1))
        except Exception as e:  # try the other host
            last = e
    raise last


def charts(symbols, range_="5d", interval="5m", tag="yahoo"):
    """Many symbols in parallel; failures go to the health monitor."""
    from . import health
    out = {}
    for s, res in http.pmap(lambda x: chart(x, range_, interval), symbols, workers=8):
        if isinstance(res, Exception):
            print("[%s] yahoo %s: %s" % (tag, s, res))
            health.note("yahoo", res)
        else:
            out[s] = res
    return out


def parse(js):
    res = (js or {}).get("chart", {}).get("result") or []
    if not res:
        return []
    r = res[0]
    ts = r.get("timestamp") or []
    q = (r.get("indicators", {}).get("quote") or [{}])[0]
    out = []
    for i, t in enumerate(ts):
        o, h, l, c = (q.get(k, [None] * len(ts))[i] for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        v = (q.get("volume") or [0] * len(ts))[i] or 0
        out.append(Bar(parse_ts(t), float(o), float(h), float(l), float(c), float(v)))
    return sort_dedupe(out)


def range_for_days(days):
    if days <= 5:
        return "5d"
    if days <= 30:
        return "1mo"
    return "60d"
