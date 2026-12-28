"""Everything the investor reads: NSE stock list, daily candles, company numbers, news, IPOs.

All of it comes from Upstox with the read-only market token (UPSTOX_ACCESS_TOKEN).
Candles are cached in HIST_DIR (the GitHub Actions cache), never in the repository.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import threading
import time
import urllib.parse

from core import http

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
API = "https://api.upstox.com"
INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
FIRST = dt.date(2015, 1, 1)
INDEX = {"NIFTY": "NSE_INDEX|Nifty 50", "NIFTY500": "NSE_INDEX|Nifty 500"}
_GATE, _LAST = threading.Lock(), [0.0]


def headers():
    return {"Accept": "application/json", "Authorization": "Bearer " + os.environ.get("UPSTOX_ACCESS_TOKEN", "")}


def get(path, gap=0.13, **kw):
    """One polite call: at most ~8 a second over all threads."""
    with _GATE:
        wait = _LAST[0] + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _LAST[0] = time.time()
    return http.get(API + path, headers(), **kw)


def q(key):
    return urllib.parse.quote(key, safe="")


def stocks():
    """{symbol: {key, isin, name}} of every ordinary NSE share."""
    out = {}
    for r in json.loads(http.get(INSTRUMENTS, raw=True)):
        if r.get("segment") == "NSE_EQ" and r.get("instrument_type") == "EQ" and str(r.get("isin", "")).startswith("INE"):
            out[r["trading_symbol"]] = {"key": r["instrument_key"], "isin": r["isin"], "name": r.get("name", "")}
    return out


def _parse(candles):
    """[date ordinal, open, high, low, close, volume], oldest first."""
    rows = {}
    for c in candles or []:
        d = dt.date.fromisoformat(str(c[0])[:10]).toordinal()
        o, h, l, cl = (float(x) for x in c[1:5])
        if min(o, h, l, cl) > 0:
            rows[d] = [d, o, max(h, o, cl), min(l, o, cl), cl, float(c[5] or 0)]
    return [rows[d] for d in sorted(rows)]


def fetch_daily(key, first, last):
    """Upstox gives up to 10 years of daily candles per call."""
    rows, hi = [], last
    while hi >= first:
        lo = max(first, hi - dt.timedelta(days=3600))
        got = _parse(((get("/v3/historical-candle/%s/days/1/%s/%s" % (q(key), hi, lo)) or {}).get("data") or {}).get("candles"))
        rows = got + rows
        if not got:
            break
        hi = lo - dt.timedelta(days=1)
    return rows


def load_daily(keys, folder, today, first=FIRST, log=print, workers=6):
    """{label: rows} up to `today`. A split or bonus rewrites a stock's whole past, so a stock
    is downloaded again when its overlap with the cached copy no longer matches."""
    os.makedirs(folder, exist_ok=True)

    def one(item):
        name, key = item
        path = os.path.join(folder, name.replace("/", "_") + ".json.gz")
        old = []
        if os.path.exists(path):
            with gzip.open(path, "rt") as f:
                old = json.load(f)
        if old and old[-1][0] >= today.toordinal():
            return old
        rows = None
        if old:
            new = fetch_daily(key, dt.date.fromordinal(old[max(0, len(old) - 6)][0]), today)
            past = {r[0]: r[4] for r in new}
            same = [r for r in old[-6:] if r[0] in past]
            if same and all(abs(past[r[0]] / r[4] - 1) < 0.002 for r in same):
                rows = [r for r in old if r[0] < new[0][0]] + new
        if rows is None:
            rows = fetch_daily(key, first, today)
        if rows:
            with gzip.open(path + ".tmp", "wt") as f:
                json.dump(rows, f, separators=(",", ":"))
            os.replace(path + ".tmp", path)
        return rows
    out, bad = {}, []
    for (name, _), res in http.pmap(one, keys.items(), workers=workers):
        if isinstance(res, Exception):
            bad.append("%s: %s" % (name, str(res)[:120]))
        elif res:
            out[name] = res
    log("[invest] daily candles: %d of %d stocks, %d candles%s" % (
        len(out), len(keys), sum(len(r) for r in out.values()), "; %d failed, e.g. %s" % (len(bad), bad[0]) if bad else ""))
    return out


def add_today(rows, keys, now, log=print, workers=6, get=get):
    """The history endpoint gets a day's candle only hours after the close, so the evening scan takes
    today's from the intraday endpoint. Changes rows in place (never the cache: the final candle may
    differ a little). Returns how many got one. Nothing before 15:45 IST, the day is not over."""
    ist = now.astimezone(IST)
    today = ist.date().toordinal()
    if ist.time() < dt.time(15, 45):
        return 0
    todo = {n: k for n, k in keys.items() if rows.get(n) and rows[n][-1][0] < today}

    def one(item):
        return [r for r in _parse(((get("/v3/historical-candle/intraday/%s/days/1" % q(item[1]), retries=1, timeout=12) or {}).get("data") or {}).get("candles")) if r[0] == today]
    n = bad = 0
    for (name, _), res in http.pmap(one, todo.items(), workers=workers):
        if isinstance(res, Exception):
            bad += 1
        elif res:
            rows[name] = rows[name] + res
            n += 1
    if todo:
        log("[invest] today's candle: %d of %d%s" % (n, len(todo), ", %d failed" % bad if bad else ""))
    return n


def mtf_list(get=get):
    """{instrument key: margin in %} of the shares that can be bought on MTF today."""
    out, page, pages = {}, 1, 1
    while page <= min(pages, 60):
        d = (get("/v2/market/smartlist/mtf?page_size=50&page_number=%d" % page) or {}).get("data") or {}
        for r in d.get("smartlist") or []:
            out[r["instrument_key"]] = float(r["mtf_percent"])
        pages, page = int(d.get("total_pages") or 1), page + 1
    return out
