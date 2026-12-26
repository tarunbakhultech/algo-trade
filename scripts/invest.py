#!/usr/bin/env python3
"""Entry point of the Auto Investor (invest/): python scripts/invest.py <command>

    probe     show what the data sources answer (no secrets, changes nothing)
    study     does it work? patterns and the whole account on all daily candles since 2015
"""

import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from invest import data  # noqa: E402


def cmd_probe():
    today = dt.datetime.now(data.IST).date()

    def show(name, fn, n=900):
        try:
            print("\n== %s\n%s" % (name, json.dumps(fn())[:n]))
        except Exception as e:
            print("\n== %s\nFAILED %s" % (name, str(e)[:300]))
    st = data.stocks()
    print("stocks", len(st))
    isin, key = st["HDFCBANK"]["isin"], st["HDFCBANK"]["key"]
    show("daily", lambda: (lambda r: [len(r), r[0], r[-1]])(data.fetch_daily(key, data.FIRST, today)))
    show("RELIANCE around the Oct 2024 bonus", lambda: [r[4] for r in data.fetch_daily(st["RELIANCE"]["key"], dt.date(2024, 10, 24), dt.date(2024, 10, 31))])
    for n, k in data.INDEX.items():
        show("index " + n, lambda: (lambda r: [len(r), r[:1], r[-1:]])(data.fetch_daily(k, data.FIRST, today)))
    f = "/v2/fundamentals/%s/" % isin
    for p in ("profile", "key-ratios", "share-holdings", "corporate-actions", "income-statement?time_period=yearly",
              "income-statement?time_period=quarterly", "balance-sheet?fs=true", "cash-flow"):
        show(p, lambda: data.get(f + p), 1500)
    show("news", lambda: data.get("/v2/news?category=instrument_keys&instrument_keys=" + data.q(key)))
    for s in ("open", "upcoming", "listed"):
        show("ipos " + s, lambda: data.get("/v2/ipos?records=5&status=" + s), 1800)
    show("ipo detail", lambda: data.get("/v2/ipos/" + data.get("/v2/ipos?records=3&status=listed")["data"][0]["id"]), 2500)
    show("mtf", lambda: data.get("/v2/market/smartlist/mtf?page_size=2"))


def history():
    today = dt.datetime.now(data.IST).date()
    folder = os.environ.get("HIST_DIR", "/tmp/daily")
    st = data.stocks()
    return st, data.load_daily({s: x["key"] for s, x in st.items()}, folder, today), \
        data.load_daily({"@" + n: k for n, k in data.INDEX.items()}, folder, today)


def cmd_study():
    from invest import study
    _, daily, index = history()
    rep = study.full(daily, {k[1:]: v for k, v in index.items()})
    print("[report] " + json.dumps({k: v for k, v in rep.items() if k != "dial"}))


if __name__ == "__main__":
    {"probe": cmd_probe, "study": cmd_study}[sys.argv[1]]()
