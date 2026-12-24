"""Years of 5-minute candles for the study (core/study.py).

Upstox serves minute candles from January 2022, one month per request. Finished
months never change, so they are kept as small gzip files in HIST_DIR (the
GitHub Actions cache, not the repo) and only the newest month is fetched again.
"""

from __future__ import annotations

import datetime as dt
import gzip
import os
import time
import urllib.parse

from . import http
from .bars import Bar, sort_dedupe

FIRST = dt.date(2022, 1, 1)


def _months(first, last):
    d = first.replace(day=1)
    while d <= last:
        nxt = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        yield d, min(nxt - dt.timedelta(days=1), last), nxt <= last
        d = nxt


def _read(path, tz):
    out = []
    with gzip.open(path, "rt") as f:
        for line in f:
            t, o, h, l, c, v = line.split(",")
            out.append(Bar(dt.datetime.fromtimestamp(int(t), tz), float(o), float(h), float(l), float(c), float(v)))
    return out


def _write(path, bars):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt") as f:
        for b in bars:
            f.write("%d,%s,%s,%s,%s,%s\n" % (b.t.timestamp(), b.o, b.h, b.l, b.c, b.v))
    os.replace(tmp, path)


def load(market, names, folder, today, first=FIRST, log=print, pause=0.25):
    """{name: [Bar, ...]} for every trading day before `today`. names: {label: Upstox instrument key}."""
    from markets.india.market import API
    os.makedirs(folder, exist_ok=True)
    out = {}
    for name, key in names.items():
        bars, bad = [], 0
        for lo, hi, final in _months(first, today - dt.timedelta(days=1)):
            path = os.path.join(folder, "%s-%s.csv.gz" % (name.replace(" ", "_"), lo.strftime("%Y%m")))
            if final and os.path.exists(path):
                bars += _read(path, market.tz)
                continue
            url = "%s/v3/historical-candle/%s/minutes/5/%s/%s" % (API, urllib.parse.quote(key, safe=""), hi, lo)
            try:
                got = sort_dedupe(market._parse((http.get(url, market._headers(), retries=4) or {}).get("data", {}).get("candles")))
            except Exception as e:
                bad += 1
                log("[history] %s %s: %s" % (name, lo.strftime("%Y-%m"), str(e)[:160]))
                continue
            finally:
                time.sleep(pause)
            got = [b for b in got if dt.time(9, 15) <= b.t.astimezone(market.tz).time() < dt.time(15, 30)]
            if final:
                _write(path, got)
            bars += got
        out[name] = sort_dedupe(bars)
        log("[history] %-10s %7d candles, %s to %s%s" % (name, len(bars), bars[0].t.date() if bars else "-",
                                                         bars[-1].t.date() if bars else "-", ", %d months missing" % bad if bad else ""))
    return out
