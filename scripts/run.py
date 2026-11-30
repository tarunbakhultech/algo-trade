#!/usr/bin/env python3
"""Entry point for every job.

    python scripts/run.py tick   india            # one tick
    python scripts/run.py loop   india --minutes 350 --every 60 --commit-every 10
    python scripts/run.py review us               # weekly learning review
    python scripts/run.py verify all              # check keys / data access (prints no secrets)
    python scripts/run.py backtest india --days 20

DATA_DIR (default ./data) holds state; in Actions it is a checkout of the
`data` branch, and --commit-every pushes it so the dashboard stays fresh.
"""

import argparse
import datetime as dt
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import backtest, engine, learn  # noqa: E402
from core.bars import UTC  # noqa: E402
from core.store import Store  # noqa: E402
from core.summary import stats  # noqa: E402
from markets.registry import MARKETS, get_market  # noqa: E402

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(ROOT, "data"))


def load_keys():
    """Env vars / GitHub secrets win; config/keys.json is the fallback."""
    import json
    try:
        with open(os.path.join(ROOT, "config", "keys.json")) as f:
            keys = json.load(f)
    except (FileNotFoundError, ValueError):
        return
    for k, v in keys.items():
        if not k.startswith("_") and v and not os.environ.get(k):
            os.environ[k] = v


load_keys()


def git_commit(msg):
    if not os.path.isdir(os.path.join(DATA_DIR, ".git")) and not os.path.isfile(os.path.join(DATA_DIR, ".git")):
        return
    run = lambda *a: subprocess.run(["git", "-C", DATA_DIR] + list(a), capture_output=True, text=True)
    run("add", "-A")
    if run("diff", "--cached", "--quiet").returncode == 0:
        return
    run("commit", "-q", "-m", msg)
    for i in range(5):
        run("pull", "-q", "--rebase", "origin", "data")
        if run("push", "-q", "origin", "HEAD:data").returncode == 0:
            print("[git] pushed data: %s" % msg)
            return
        time.sleep(3 * (i + 1))
    print("[git] push failed, will retry next commit")


def markets(arg):
    return MARKETS if arg == "all" else [arg]


def cmd_tick(name):
    m = get_market(name, DATA_DIR)
    try:
        engine.tick(m, Store(DATA_DIR, name))
    except Exception as e:  # one bad tick must not kill a long loop
        print("[%s] tick error: %r" % (name, e))


def cmd_loop(name, minutes, every, commit_every):
    m = get_market(name, DATA_DIR)
    store = Store(DATA_DIR, name)
    end = time.time() + minutes * 60
    last_commit = time.time()
    while True:
        now = dt.datetime.now(UTC)
        sess = m.session(now)
        if sess and now > sess[1] + dt.timedelta(minutes=5) and not store.read_json("state.json", {}).get("positions"):
            print("[%s] session over" % name)
            break
        if sess is None:
            print("[%s] closed today" % name)
            break
        try:
            engine.tick(m, store, now)
        except Exception as e:
            print("[%s] tick error: %r" % (name, e))
        if time.time() - last_commit >= commit_every * 60:
            git_commit("%s tick %s" % (name, now.isoformat(timespec="minutes")))
            last_commit = time.time()
        if time.time() + every > end:
            break
        # wake a few seconds after the next bar boundary when every >= 60
        time.sleep(every)
    git_commit("%s loop end %s" % (name, dt.datetime.now(UTC).isoformat(timespec="minutes")))


def cmd_review(name):
    m = get_market(name, DATA_DIR)
    learn.review(m, Store(DATA_DIR, name))


def cmd_backtest(name, days):
    m = get_market(name, DATA_DIR)
    store = Store(DATA_DIR, name)
    p = engine.effective_params(m, store)
    bars = m.fetch_bars(m.symbols, dt.datetime.now(UTC), days=days)
    trades = backtest.run(m, bars, p)
    s = stats(trades)
    print("[%s] backtest %d sessions: %s" % (name, len(backtest._days(m, bars)), s))


def cmd_verify(name):
    """Checks access without printing any secret."""
    ok = True
    now = dt.datetime.now(UTC)
    for n in markets(name):
        try:
            m = get_market(n, DATA_DIR)
            print("[%s] broker: %s" % (n, m.broker.name))
            if n == "us" and m.api is not None:
                acct = m.api.account()
                print("[us] alpaca paper account status=%s equity=%s" % (acct.get("status"), acct.get("equity")))
            bars = m.fetch_bars(m.symbols[:2], now, days=3)
            for s, b in bars.items():
                print("[%s] %s: %d bars, last %s close %s" % (n, s, len(b), b[-1].t.isoformat() if b else "-",
                                                             b[-1].c if b else "-"))
            if not bars:
                ok = False
                print("[%s] NO DATA" % n)
        except Exception as e:
            ok = False
            print("[%s] FAILED: %r" % (n, e))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["tick", "loop", "review", "backtest", "verify", "commit"])
    ap.add_argument("market", nargs="?", default="all")
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--every", type=float, default=60)
    ap.add_argument("--commit-every", type=float, default=10)
    ap.add_argument("--days", type=int, default=20)
    a = ap.parse_args()
    if a.cmd == "verify":
        sys.exit(cmd_verify(a.market))
    for n in markets(a.market):
        if a.cmd == "tick":
            cmd_tick(n)
        elif a.cmd == "loop":
            cmd_loop(n, a.minutes, a.every, a.commit_every)
        elif a.cmd == "review":
            cmd_review(n)
        elif a.cmd == "backtest":
            cmd_backtest(n, a.days)
    if a.cmd in ("tick", "review"):
        git_commit("%s %s %s" % (a.market, a.cmd, dt.datetime.now(UTC).isoformat(timespec="minutes")))


if __name__ == "__main__":
    main()
