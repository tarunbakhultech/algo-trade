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
    """Replays the live rules over the last `days` sessions and saves
    <market>/backtest.json for the dashboard."""
    from core.summary import group, max_drawdown
    m = get_market(name, DATA_DIR)
    store = Store(DATA_DIR, name)
    p = engine.effective_params(m, store)
    now = dt.datetime.now(UTC)
    bars = m.fetch_bars(m.symbols, now, days=days)
    sessions = [d for d in backtest._days(m, bars) if m.session_for_day(d)]
    sessions = [d for d in sessions if m.session_for_day(d)[1] <= now][-days:]
    trades = backtest.run(m, bars, p, sessions)
    trades.sort(key=lambda t: t["exit_time"])
    s = stats(trades)
    eq, curve = m.capital, [{"t": sessions[0].isoformat() if sessions else now.isoformat(), "equity": m.capital}]
    daily = {}
    for t in trades:
        eq += t["pnl"]
        curve.append({"t": t["exit_time"], "equity": round(eq, 2)})
        daily[t["exit_time"][:10]] = daily.get(t["exit_time"][:10], 0.0) + t["pnl"]
    out = {
        "ran_at": now.isoformat(),
        "sessions": len(sessions),
        "from": sessions[0].isoformat() if sessions else None,
        "to": sessions[-1].isoformat() if sessions else None,
        "symbols": len(bars),
        "capital": m.capital,
        "stats": s,
        "return_pct": round((eq / m.capital - 1) * 100, 3),
        "max_drawdown_pct": max_drawdown([c["equity"] for c in curve]),
        "equity_curve": curve,
        "daily_pnl": [{"date": k, "pnl": round(v, 2)} for k, v in sorted(daily.items())],
        "by_symbol": group(trades, lambda t: t["symbol"]),
        "by_reason": group(trades, lambda t: t["reason"]),
        "by_regime": group(trades, lambda t: t.get("features", {}).get("regime")),
        "trades": [dict(t, pnl=round(t["pnl"], 2), r=round(t["r"], 3)) for t in trades[-60:][::-1]],
    }
    store.write_json("backtest.json", out)
    print("[%s] backtest %d sessions, %d symbols: %s" % (name, len(sessions), len(bars), s))


def publish(name, force=False):
    """Copy the market's summary + backtest into dashboard/data/<market>.json on
    main, which Vercel redeploys on push. Throttled: pushes when trades or
    positions changed, or the last publish is 30+ minutes old."""
    from core.summary import upcoming_sessions
    store = Store(DATA_DIR, name)
    m = get_market(name, DATA_DIR)
    from core.summary import build_summary
    st = store.read_json("state.json") or engine.new_state(m)
    summ = build_summary(m, store, st, engine.effective_params(m, store))
    now = dt.datetime.now(UTC)
    summ["sessions"] = upcoming_sessions(m, now.isoformat())
    summ["schedule"] = m.config.get("schedule_text", "")
    summ["about"] = m.config.get("about", "")
    summ["broker"] = m.broker.name
    out_dir = os.path.join(ROOT, "dashboard", "data")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name + ".json")
    old = None
    try:
        import json
        with open(path) as f:
            old = json.load(f)
    except Exception:
        pass
    doc = {"published_at": now.isoformat(), "summary": summ, "backtest": store.read_json("backtest.json")}
    if old and not force:
        os_ = old.get("summary", {})
        changed = (os_.get("stats", {}).get("trades") != summ.get("stats", {}).get("trades")
                   or len(os_.get("open_positions", [])) != len(summ.get("open_positions", []))
                   or (old.get("backtest") or {}).get("ran_at") != (doc["backtest"] or {}).get("ran_at"))
        try:
            age = (now - dt.datetime.fromisoformat(old["published_at"])).total_seconds() / 60
        except Exception:
            age = 999
        if not changed and age < 30:
            print("[publish] %s unchanged, last publish %.0f min ago, skipping" % (name, age))
            return
    import json
    with open(path, "w") as f:
        json.dump(doc, f, separators=(",", ":"), default=str)
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("[publish] wrote %s (not pushing outside Actions)" % path)
        return
    run = lambda *a: subprocess.run(["git", "-C", ROOT] + list(a), capture_output=True, text=True)
    run("config", "user.name", "algo-trade-bot")
    run("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    run("add", path)
    if run("diff", "--cached", "--quiet").returncode == 0:
        return
    run("commit", "-q", "-m", "dashboard data: %s %s" % (name, now.isoformat(timespec="minutes")))
    for i in range(5):
        run("fetch", "-q", "--depth=50", "origin", "main")
        run("rebase", "-q", "origin/main")
        if run("push", "-q", "origin", "HEAD:main").returncode == 0:
            print("[publish] pushed dashboard data for %s" % name)
            return
        time.sleep(3 * (i + 1))
    print("[publish] push failed")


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
    ap.add_argument("cmd", choices=["tick", "loop", "review", "backtest", "verify", "publish"])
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
        elif a.cmd == "publish":
            publish(n, force=True)
    if a.cmd in ("tick", "review", "backtest", "loop"):
        git_commit("%s %s %s" % (a.market, a.cmd, dt.datetime.now(UTC).isoformat(timespec="minutes")))
        for n in markets(a.market):
            try:
                publish(n, force=a.cmd != "tick")
            except Exception as e:
                print("[publish] %s failed: %r" % (n, e))


if __name__ == "__main__":
    main()
