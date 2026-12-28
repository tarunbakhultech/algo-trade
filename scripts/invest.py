#!/usr/bin/env python3
"""Entry point of the Auto Investor (invest/): python scripts/invest.py <command>

    probe     show what the data sources answer (no secrets, changes nothing)
    study     does it work? patterns and the whole account on all daily candles since 2015
    targets   would a fixed profit target have helped the chosen rules?
    quicks    do short MTF trades on top of the normal account pay?
    robust    how much of the result is luck? the rules on 24 slightly different markets
    nightly   read all stocks, write tomorrow's plan and the IPO list, refresh the dashboard
"""

import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.store import Store  # noqa: E402
from invest import data  # noqa: E402

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(ROOT, "data"))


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
    if os.path.isdir(DATA_DIR):
        Store(DATA_DIR, "invest").write_json("study.json", rep)
    print("[report] " + json.dumps(rep))


def cmd_targets():
    from invest import runner, study
    _, daily, index = history()
    study.targets(daily, {k[1:]: v for k, v in index.items()}, runner.config()["rules"])


def cmd_quicks():
    from invest import runner, study
    _, daily, index = history()
    study.quicks(daily, {k[1:]: v for k, v in index.items()}, runner.config()["rules"])


def cmd_robust():
    from invest import runner, study
    _, daily, index = history()
    study.robust(daily, {k[1:]: v for k, v in index.items()}, runner.config()["rules"])


def cmd_nightly():
    from invest import control, ipo, nightly, runner
    cfg, store, now = runner.config(), Store(DATA_DIR, "invest"), dt.datetime.now(dt.timezone.utc)
    st, daily, index = history()
    if data.add_today(index, {"@" + n: k for n, k in data.INDEX.items()}, now):      # no candle on a holiday: nothing to add
        data.add_today(daily, {s: x["key"] for s, x in st.items()}, now)
    held = (store.read_json("state.json") or {}).get("positions") or {}
    n5 = index["@NIFTY500"]
    day = dt.date.fromordinal(n5[-1][0])          # the last finished session, also when run on a holiday
    plan = nightly.build(daily, st, held, cfg["rules"], day, runner.holidays(), DATA_DIR, now, index=n5)
    store.write_json("plan.json", plan)
    print("[nightly] plan for %s: %d to buy, %d to watch, sell %s, health %s" % (plan["for"], len(plan["buy"]), len(plan["watch"]), plan["sell"], plan["health"]))
    print("[nightly] short MTF trades: %s" % ([(p["symbol"], p["score"]) for p in plan["quick"]] or plan["quick_why"]))
    for p in plan["buy"][:10]:
        print("   %-12s %5.1f  %s" % (p["symbol"], p["score"], p["why"]))
    ctl, joined = control.read(cfg, (store.read_json("state.json") or {}).get("control"))
    print("[control] read %s, auto buy %s, auto sell %s" % (joined, ctl["auto_buy"], ctl["auto_sell"]))
    try:
        store.write_json("ipo.json", {"at": now.isoformat(), "list": ipo.fetch(day, ctl["gmp"])})
    except Exception as e:
        print("[ipo] %s" % str(e)[:200])
        store.write_json("ipo.json", {"at": now.isoformat(), "list": [], "error": "A new Upstox token is needed" if "401" in str(e) else "Upstox did not answer"})
    print("[publish] %s" % runner.publish(DATA_DIR))


if __name__ == "__main__":
    {"probe": cmd_probe, "study": cmd_study, "targets": cmd_targets, "quicks": cmd_quicks, "robust": cmd_robust, "nightly": cmd_nightly}[sys.argv[1]]()
