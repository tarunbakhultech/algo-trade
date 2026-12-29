#!/usr/bin/env python3
"""Entry point for every job.

    python scripts/run.py tick   india            # one tick
    python scripts/run.py auto   india --minutes 170  # public repo: whole session; private: one tick
    python scripts/run.py loop   india --minutes 350 --every 60 --commit-every 10
    python scripts/run.py review india            # weekly learning review
    python scripts/run.py verify all              # check keys / data access (prints no secrets)
    python scripts/run.py backtest india --days 20

DATA_DIR (default ./data) holds state; in Actions it is a checkout of the
`data` branch, and --commit-every pushes it so the dashboard stays fresh.
"""

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import signal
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
        if run("pull", "-q", "--rebase", "-X", "theirs", "origin", "data").returncode:  # theirs = the commit being replayed, ours
            run("rebase", "--abort")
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


def _tick_timeout(*_):
    raise TimeoutError("took too long, stopped")


def _sleep_to_next_bar(every):
    """every > 0: plain sleep. every == 0: wake 20 s after the next 5-minute bar closes."""
    if every > 0:  # align to the minute (+20 s, so the last 1/5-min candle is published)
        now = time.time()
        time.sleep(max(5, (int(now // every) + 1) * every + 20 - now))
        return
    now = time.time()
    nxt = (int(now // 300) + 1) * 300 + 20
    time.sleep(max(5, nxt - now))


def pool_members(name):
    """Markets that must run in the same process as `name` (shared capital pool)."""
    from core.market import load_pool
    pool = load_pool(name)
    return list(pool["markets"]) if pool else [name]


_WATCH_MARKETS = {}


# GitHub skips or delays scheduled runs. The keeper starts what is missing: (days, UTC time, inputs).
WEEKDAYS, SATURDAY = range(5), (5,)
SCHEDULE = {
    "lab": ((WEEKDAYS, (10, 40), {"market": "auto"}), (SATURDAY, (6, 0), {"market": "auto"})),
    "backtest": ((WEEKDAYS, (11, 0), None),),        # with the nightly review
    "invest": ((WEEKDAYS, (13, 5), None),),
    "review": ((SATURDAY, (4, 0), None),),
    "study": ((SATURDAY, (8, 0), None),),
}


def slot(name, now):
    """(start, inputs) of the newest slot of today whose time has come, 15 minutes of grace included, or None."""
    out = None
    for days, (h, m), inputs in SCHEDULE[name]:
        start = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if now.weekday() in days and now >= start + dt.timedelta(minutes=15):
            out = (start, inputs)
    return out


def missed(runs, start):
    """True while no run since `start` worked or is under way; three failed ones are enough."""
    today = [r for r in runs if dt.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")) >= start]
    return len(today) < 3 and all(r.get("status") == "completed" and r.get("conclusion") != "success" for r in today)


def start_missed(now):
    """The keeper's round, every 15 minutes: starts each daily or weekly job that GitHub skipped."""
    if time.time() - _WATCH_MARKETS.get("jobs_checked", 0) < 900:
        return
    _WATCH_MARKETS["jobs_checked"] = time.time()
    for name in SCHEDULE:
        try:
            s = slot(name, now)
            if not s:
                continue
            runs = (_gh("GET", "/actions/workflows/%s.yml/runs?per_page=10" % name) or {}).get("workflow_runs", [])
            if missed(runs, s[0]):
                _gh("POST", "/actions/workflows/%s.yml/dispatches" % name, dict({"ref": "main"}, **({"inputs": s[1]} if s[1] else {})))
                print("[watchdog] %s was skipped by GitHub: started it" % name)
        except Exception as e:
            print("[watchdog] %s: %r" % (name, e))


def watchdog(running):
    """GitHub's scheduler skips runs. Every running bot checks the OTHER pool
    leads (now only india): if that market is open and its bot has been
    silent for 20+ minutes with no run queued, it starts that market's
    workflow. Needs only the built-in GITHUB_TOKEN (actions: write)."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    now = dt.datetime.now(UTC)
    for lead in ("india",):
        if lead in running:
            continue
        try:
            if lead not in _WATCH_MARKETS:
                _WATCH_MARKETS[lead] = get_market(lead, DATA_DIR)
            sess = _WATCH_MARKETS[lead].session(now)
            if not sess or not (sess[0] - dt.timedelta(minutes=5) <= now < sess[1] - dt.timedelta(minutes=10)):
                continue
            st = Store(DATA_DIR, lead).read_json("state.json", {}) or {}
            last = st.get("last_tick")
            if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < 20 * 60:
                continue
            runs = (_gh("GET", "/actions/workflows/%s.yml/runs?per_page=5" % lead) or {}).get("workflow_runs", [])
            if any(r.get("status") in ("queued", "in_progress", "waiting", "pending", "requested") and not _stuck(r) for r in runs):
                continue
            _gh("POST", "/actions/workflows/%s.yml/dispatches" % lead, {"ref": "main"})
            print("[watchdog] %s is open but its bot was silent since %s: started it" % (lead, last))
        except Exception as e:
            print("[watchdog] %s: %r" % (lead, e))
    if "keeper" in running:
        start_missed(now)
    else:
        try:
            runs = (_gh("GET", "/actions/workflows/keeper.yml/runs?per_page=5") or {}).get("workflow_runs", [])
            if not any(r.get("status") in ("queued", "in_progress", "waiting", "pending", "requested") and not _stuck(r) for r in runs):
                _gh("POST", "/actions/workflows/keeper.yml/dispatches", {"ref": "main"})
                print("[watchdog] keeper was not running: started it")
        except Exception as e:
            print("[watchdog] keeper: %r" % (e,))


def cmd_keeper(minutes):
    """Always on (public repo only). Every 5 minutes it starts any market that is open (or
    opens within 5 min) but whose bot is silent; while the market is closed it runs the night
    desk (core/nightdesk.py). It hands over to a fresh run before the 6-hour job limit, which
    makes the bots independent of GitHub's unreliable cron."""
    if not repo_is_public():
        print("[keeper] private repo: not running (would use paid minutes)")
        return
    from core import live, nightdesk
    clock = lambda: dt.datetime.now(UTC)
    live.restore(ROOT)
    desk = nightdesk.Desk(DATA_DIR, {n: get_market(n, DATA_DIR) for n in pool_members("india")},
                          push=lambda doc: live.push(ROOT, "session.json", doc))
    desk.heartbeat(clock)
    end, checked = time.time() + minutes * 60, 0.0
    waiting = False
    while time.time() + 300 < end and not waiting:
        if time.time() - checked >= 300:
            checked = time.time()
            subprocess.run(["git", "-C", DATA_DIR, "pull", "-q", "--rebase", "-X", "theirs", "origin", "data"], capture_output=True)
            watchdog({"keeper"})
            waiting = _asked_to_restart("keeper")
        job = None
        signal.signal(signal.SIGALRM, _tick_timeout)
        signal.alarm(int(max(60, min(900, end - time.time() - 60))))   # a stuck job must not stop the guard
        try:
            job = desk.step(clock())
        except Exception as e:
            print("[desk] %r" % (e,))
        finally:
            signal.alarm(0)
        if job:
            git_commit("desk: %s" % job)
        time.sleep(5 if job else 30)
    desk.stop()
    if waiting:
        print("[keeper] a fresh run is waiting: handing over")
        return
    try:
        _gh("POST", "/actions/workflows/keeper.yml/dispatches", {"ref": "main"})
        print("[keeper] handed over to the next keeper run")
    except Exception as e:
        print("[keeper] could not chain: %r" % (e,))


def cmd_desk(jobs):
    """Research: every night-desk job once, printed only (nothing is published)."""
    from core import live, nightdesk
    # a fresh machine: today's settings and signals come from the public data branch
    subprocess.run(["git", "-C", ROOT, "fetch", "-q", "--depth=1", "origin", "data"], capture_output=True)
    for n in pool_members("india"):
        for f in ("study.json", "params.json", "lab.json", "state.json"):
            r = subprocess.run(["git", "-C", ROOT, "show", "FETCH_HEAD:%s/%s" % (n, f)], capture_output=True, text=True)
            if r.returncode == 0:
                Store(DATA_DIR, n).write_json(f, json.loads(r.stdout))
    desk = nightdesk.Desk(DATA_DIR, {n: get_market(n, DATA_DIR) for n in pool_members("india")})
    for k in (0, 1, 2, 3, 4):
        src, where, text, *_ = desk.passage(k)
        print("[desk] can read: %s, %s, %d characters: %r" % (src, where, len(text), text[2000:2100]))
    for job in jobs or ("prep", "whatif", "news", "brief", "read", "test", "test", "test"):
        t0 = time.time()
        try:
            getattr(desk, "do_" + job)(dt.datetime.now(UTC))
        except Exception as e:
            print("[desk] %s FAILED: %r" % (job, e))
        print("[desk] %s took %.0f s" % (job, time.time() - t0))
    for x in live.STATE["feed"]:
        print("   ", x["who"], "|", x["text"])
    print(json.dumps({"prep": desk.store.read_json("prep.json"), "tests": desk.board(), "notes": desk.store.read_lines("notes.jsonl"), **nightdesk.papers(desk.store)}, ensure_ascii=False))


def _stuck(r):
    """GitHub sometimes leaves a run "queued" for ever: it never starts and cannot be cancelled
    (29 Dec 2026: every new bot handed over to such a run and nobody traded). A run that really
    waits for another one is "pending", so an old "queued" one counts as not there."""
    try:
        age = dt.datetime.now(UTC) - dt.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
        return r.get("status") == "queued" and age > dt.timedelta(minutes=8)
    except (KeyError, ValueError):
        return False


def _asked_to_restart(name):
    """A run started by hand or by the dashboard is waiting for this one to finish."""
    try:
        runs = (_gh("GET", "/actions/workflows/%s.yml/runs?per_page=5&event=workflow_dispatch" % name) or {}).get("workflow_runs", [])
        return any(r.get("status") in ("queued", "pending", "waiting") and not _stuck(r) for r in runs)
    except Exception:
        return False


def narrator(who):
    """A log function for the long jobs: prints, and shows the newest lines on the dashboard."""
    from core import lease, live
    lines, last = [], [0.0]

    def log(msg="", **_):
        print(msg)
        lines.append([dt.datetime.now(UTC).isoformat(timespec="seconds"), str(msg)[:180]])
        del lines[:-30]
        if lease.me() != "local" and time.time() - last[0] > 45:
            last[0] = time.time()
            live.push(ROOT, "train.json", {"at": lines[-1][0], "who": who, "lines": lines})

    def done():
        last[0] = 0.0
        log("%s: done" % who)
    log.done = done
    return log


def cmd_loop(name, minutes, every, commit_every):
    """Runs ticks for up to `minutes` for `name` and every market in its capital
    pool (same process, so the shared cash is always consistent), publishing the
    dashboard as it goes. Options markets tick every minute, stocks after each
    5-minute bar. Returns True when the session is still running."""
    names = pool_members(name)
    ms = {n: get_market(n, DATA_DIR) for n in names}
    stores = {n: Store(DATA_DIR, n) for n in names}
    fast = any(getattr(m, "options_engine", False) for m in ms.values())
    every = 60 if fast and every == 0 else every
    end = time.time() + minutes * 60
    last_commit = time.time()
    still_open = False
    first = True
    last_watch = 0.0
    from core import lease
    host = lease.me()

    def claim():
        """Reports in and pushes it, then says whether this machine may trade."""
        now = dt.datetime.now(UTC)
        ok, why = lease.may_trade(DATA_DIR, host, now)
        lease.note(DATA_DIR, host, now, trading=ok)
        return ok, why

    sess0 = ms[names[0]].session(dt.datetime.now(UTC))
    if host != "local" and sess0 and sess0[0] - dt.timedelta(minutes=30) <= dt.datetime.now(UTC) <= sess0[1] + dt.timedelta(minutes=5):
        ok, why = claim()
        git_commit("%s: %s" % (host, "trading" if ok else "waiting"))
        if ok:  # the push also pulled: somebody may have started in the same minute
            ok, why = claim()
        if not ok:
            print("[%s] not trading here: %s" % (name, why))
            return False
    while True:
        if time.time() - last_watch >= 15 * 60:
            watchdog(names)
            last_watch = time.time()
        now = dt.datetime.now(UTC)
        lead = ms[names[0]]
        sess = lead.session(now)
        if sess is None:
            print("[%s] closed today" % name)
            break
        today = now.astimezone(lead.tz).date().isoformat()
        if now > sess[1] + dt.timedelta(minutes=5) and not any(  # carried trades wait for the next session
                q.get("carried_on") != today for n in names for q in (stores[n].read_json("state.json", {}).get("positions") or {}).values()):
            print("[%s] session over" % name)
            break
        if now < sess[0] - dt.timedelta(minutes=30):
            print("[%s] too early (opens %s), the schedule will start me again" % (name, sess[0].isoformat()))
            break
        changed = False
        for n in names:
            m, store = ms[n], stores[n]
            if not getattr(m, "options_engine", False) and not first and now.minute % 5 != 0 \
                    and not store.read_json("state.json", {}).get("positions"):
                continue  # stocks: entries only on 5-minute closes
            before = len(store.read_lines("trades.jsonl")), sorted((store.read_json("state.json", {}) or {}).get("positions", {}))
            t0 = time.time()
            signal.signal(signal.SIGALRM, _tick_timeout)
            signal.alarm(240)  # a hung data feed must never freeze the whole session
            try:
                engine.tick(m, store, now)
            except Exception as e:
                print("[%s] tick error: %r" % (n, e))
                from core import health
                health.note("bot", e, kind="network" if "timed out" in str(e).lower() else "tick")
            finally:
                signal.alarm(0)
            took = time.time() - t0
            if took > 60:
                print("[%s] slow tick: %.0f s" % (n, took))
            after = len(store.read_lines("trades.jsonl")), sorted((store.read_json("state.json", {}) or {}).get("positions", {}))
            changed = changed or after != before
        first = False
        if name == "india":   # the Auto Investor's paper account rides along; its trouble must not touch this loop
            signal.signal(signal.SIGALRM, _tick_timeout)
            signal.alarm(60)
            try:
                from invest import runner
                runner.tick(DATA_DIR, now)
                if host != "local":
                    runner.publish(DATA_DIR)
            except Exception as e:
                print("[invest] tick error: %r" % (e,))
            finally:
                signal.alarm(0)
        if host != "local":
            from core import claude_api, live, nightdesk
            try:
                extra = nightdesk.waiting(DATA_DIR, live.STATE["charts"], now, lead.tz)
            except Exception as e:
                print("[desk] %r" % (e,))
                extra = {}
            live.push(ROOT, "session.json", dict(live.document(dt.datetime.now(UTC), claude_api.meter(DATA_DIR, now)), **extra))
        if changed or time.time() - last_commit >= commit_every * 60:
            lease.note(DATA_DIR, host, now)
            git_commit("%s tick %s" % (name, now.isoformat(timespec="minutes")))
            try:
                publish(name)
            except Exception as e:
                print("[publish] %r" % (e,))
            last_commit = time.time()
            ok, why = lease.may_trade(DATA_DIR, host, now)  # the push above also pulled the other side's report
            if not ok:
                print("[%s] handing over: %s" % (name, why))
                lease.note(DATA_DIR, host, now, trading=False)
                break
            if host == "github" and _asked_to_restart(name):
                print("[%s] a fresh run was asked for (new key or new code): handing over" % name)
                break
        if time.time() + max(every, 300) > end:
            still_open = True
            break
        _sleep_to_next_bar(every)
    git_commit("%s loop end %s" % (name, dt.datetime.now(UTC).isoformat(timespec="minutes")))
    return still_open


def _gh(method, path, body=None):
    import urllib.request
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not tok or not repo:
        return None
    req = urllib.request.Request("https://api.github.com/repos/%s%s" % (repo, path), method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def repo_is_public():
    try:
        info = _gh("GET", "")
        return info is not None and info.get("private") is False
    except Exception as e:
        print("[auto] could not read repo visibility: %r" % (e,))
        return False


def cmd_auto(name, minutes):
    """Public repo (unlimited Actions minutes): stay on for the whole session,
    one check per minute (options) / 5-minute bar (stocks), and start the next
    run before this one times out. Private repo: one tick (free 2,000 minutes)."""
    if not repo_is_public():
        print("[auto] private repo: single tick")
        for n in pool_members(name):
            cmd_tick(n)
        return
    print("[auto] public repo: continuous mode for up to %d minutes" % minutes)
    if cmd_loop(name, minutes, 0, 5):
        try:
            _gh("POST", "/actions/workflows/%s.yml/dispatches" % name, {"ref": "main"})
            print("[auto] session still open: started the next run")
        except Exception as e:
            print("[auto] could not start the next run: %r (the schedule will)" % (e,))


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
    bars = m.fetch_all(m.symbols, now, days=days)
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
        "symbols": len([k for k in bars if not k.startswith("@")]),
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
    cmp = {}
    for setup in ("smart", "orb", "breakout"):
        alt = trades if setup == p.get("setup") else backtest.run(m, bars, dict(p, setup=setup), sessions)
        st_ = stats(alt)
        st_["return_pct"] = round(sum(t["pnl"] for t in alt) / m.capital * 100, 3)
        cmp[setup] = st_
        print("[%s] compare %-8s trades %3d win %5.1f%% pnl %10.2f ret %6.2f%% avgR %.3f PF %s" % (
            name, setup, st_["trades"], st_["win_rate"], st_["pnl"], st_["return_pct"], st_["avg_r"], st_["profit_factor"]))
    out["compare"] = cmp
    out["context"] = sorted(k[1:] for k in bars if k.startswith("@"))
    out["by_setup"] = group(trades, lambda t: (t.get("features", {}).get("setup") or "") + "-" + t["side"])
    store.write_json("backtest.json", out)
    print("[%s] backtest %d sessions, %d symbols: %s" % (name, len(sessions), len(bars), s))


def cmd_nightly(days=80):
    """India only: score the day's Claude checks, Claude's review, tested experiments."""
    from core import nightly
    ms = {n: get_market(n, DATA_DIR) for n in pool_members("india")}
    return nightly.run(DATA_DIR, ms, {n: Store(DATA_DIR, n) for n in ms}, dt.datetime.now(UTC), days, narrator("Auditor: reviewing the day's trades"))


LAB_DAYS = {"india": 80, "indexopt": 80}


def cmd_lab(name, days=0):
    """Strategy Lab (see core/lab.py): walk-forward test of every candidate
    strategy on this market, writes <market>/lab.json. Live trading only uses a
    strategy that passes; otherwise the market stays watch-only."""
    from core import lab
    m = get_market(name, DATA_DIR)
    store = Store(DATA_DIR, name)
    p = engine.effective_params(m, store)
    now = dt.datetime.now(UTC)
    days = days or LAB_DAYS.get(name, 55)
    bars = m.fetch_all(m.symbols, now, days=days)
    sessions = [d for d in backtest._days(m, bars) if m.session_for_day(d) and m.session_for_day(d)[1] <= now][-days:]
    if len(sessions) < 25:
        print("[lab %s] only %d sessions of data, need 25+" % (name, len(sessions)))
        return
    rep = lab.walk_forward(m, bars, p, sessions, backtest.run, rules=m.config.get("lab_rules"), log=narrator("Strategy Lab: %s, last %d days" % (name, len(sessions))))
    store.write_json("lab.json", rep)
    o = rep["oos"]
    print("[lab %s] unseen days: %d trades, return %.2f%%, PF %.2f, dd %.2f%%, %d/%d windows positive -> %s %s" % (
        name, o["trades"], o["return_pct"], o["pf"], o["max_dd_pct"], o["folds_positive"], o["folds_traded"],
        "PASS" if rep["passed"] else "FAIL", rep.get("pick_label") or ""))
    for k, v in rep["checks"].items():
        print("   [%s] %s" % ("ok" if v else "--", k))
    pr = rep.get("probation")
    print("[lab %s] probation: %s" % (name, pr and "%s, last 10 days %s, last 3 %s" % (pr["label"], pr["last10"], pr["last3"])))


def cmd_study(name, folder):
    """Every setup on every 5-minute candle since 2022 (see core/study.py). Candles are
    cached in HIST_DIR; the signal table goes to `folder`."""
    log = narrator("Trainer: %s, 2022 to now" % name)
    path = os.path.join(folder, "signals-%s.csv.gz" % name)
    if not os.path.exists(path):
        _scan_history(name, path, log)
    from core import playbook, proof, study
    rep = proof.run(path, name, log)
    m, bars = _load_history(name)
    rep["candles"] = sum(len(b) for k, b in bars.items() if k[1:] not in bars)
    book = playbook.draft(rep) if getattr(m, "options_engine", False) else None  # stocks: study only, the Lab decides
    if book:
        old = dict(m.params, entries_paused=False)
        old["brain"] = dict(old.get("brain") or {}, **playbook.NO_BRAKES)
        blind = playbook.draft(rep, blind=True) or book
        lab = {z: "size %.2f%%" % z[0] for z in playbook.SIZES}
        res = study.portfolio(m, bars, dict({"old rules": old}, **{
            lab[z]: playbook.params(m.params, dict(book, size=z), replay=True) for z in playbook.SIZES}), log)
        size = playbook.pick_size({z: res[lab[z]] for z in playbook.SIZES})
        same = {(e["setup"], e["k"]) for e in blind["entries"]} == {(e["setup"], e["k"]) for e in book["entries"]}
        res["playbook"] = res[lab[size]]
        res["blind"] = res["playbook"] if same else study.portfolio(
            m, bars, {"blind": playbook.params(m.params, dict(blind, size=size), replay=True)}, log)["blind"]
        ok, checks = playbook.approve(res["playbook"], res["old rules"], res["blind"])
        rep["playbook"] = dict(book, size=size, approved=ok, checks=checks, replay=res, blind_same=same)
        log("[playbook %s] approved=%s %s" % (name, ok, checks))
    st = Store(DATA_DIR, name)
    hist = (st.read_json("study.json", {}) or {}).get("history", [])
    pb = rep.get("playbook") or {}
    rep["history"] = (hist + [{"at": rep["at"], "signals": rep["signals"], "approved": bool(pb.get("approved")),
                               "setups": [e["setup"] for e in pb.get("entries", [])]}])[-26:]
    st.write_json("study.json", rep)
    print("[report %s] %s" % (name, json.dumps({k: v for k, v in rep.items() if k not in ("setups", "model")})))  # for the Actions log
    log.done()


def cmd_book(name, variants_json):
    """Research: replay the whole book on all years. variants_json: {label: {param: value}};
    an entry named "base" is applied under every other one."""
    from core import study
    m, bars = _load_history(name)
    vs = json.loads(variants_json)
    base = dict(m.params, entries_paused=False)
    common = vs.pop("base", {})
    study.portfolio(m, bars, {k: dict(base, **dict({} if v.get("live") else common, **v)) for k, v in vs.items()})


def _load_history(name):
    """(market, {symbol: bars since 2022}); downloads only what the cache does not have."""
    from core import history
    m = get_market(name, DATA_DIR)
    ctx = m.config.get("context") or {}
    keys = m.instrument_keys()
    names = {s: keys[s] for s in m.symbols if s in keys}
    names.update({"@" + n: k for n, k in (ctx.get("indices") or {}).items() if n not in names})
    names["@VIX"] = ctx["vix"]
    bars = history.load(m, names, os.environ.get("HIST_DIR", os.path.join(DATA_DIR, "history")), dt.datetime.now(m.tz).date())
    bars.update({"@" + n: bars[n] for n in (ctx.get("indices") or {}) if n in bars})
    print("[study %s] %d candles" % (name, sum(len(b) for k, b in bars.items() if k[1:] not in bars)))
    return m, bars


def _scan_history(name, path, log=print):
    import csv
    import gzip
    from core import study
    from core.strategy import LAB_SETUPS
    m, bars = _load_history(name)
    rows = study.scan(m, m.params, bars, ("smart", "orb") + LAB_SETUPS, log)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(study.COLUMNS)
        w.writerows(rows)


def lab_due(name, hours=20):
    """Never ran, too old, or a session has closed since (GitHub's own schedule can be hours late)."""
    lab = Store(DATA_DIR, name).read_json("lab.json", {}) or {}
    if not lab.get("ran_at"):
        return True
    now, ran = dt.datetime.now(UTC), dt.datetime.fromisoformat(lab["ran_at"])
    s = get_market(name, DATA_DIR).session(now)
    return (now - ran).total_seconds() > hours * 3600 or bool(s and ran < s[1] and now > s[1] + dt.timedelta(minutes=20))


def lab_markets(arg):
    """'auto' = markets that are closed now (no live run to disturb) and whose lab is due."""
    if arg != "auto":
        return markets(arg)
    now = dt.datetime.now(UTC)
    out = []
    for n in MARKETS:
        try:
            sess = get_market(n, DATA_DIR).session(now)
            open_now = sess and sess[0] - dt.timedelta(minutes=20) <= now < sess[1] + dt.timedelta(minutes=10)
        except Exception:
            open_now = False
        if not open_now and lab_due(n):
            out.append(n)
    return out


_SWEEP = None


def _sweep_one(combo):
    return _SWEEP(combo)


def cmd_sweep(name, days, grid_json):
    """Research only (changes nothing): backtests a small grid of settings on
    the last `days` sessions, split 70/30 so you can see if a setting also
    holds up on the newer days it was not picked on."""
    import itertools
    m = get_market(name, DATA_DIR)
    p = engine.effective_params(m, Store(DATA_DIR, name))
    now = dt.datetime.now(UTC)
    bars = m.fetch_all(m.symbols, now, days=days)
    sessions = [d for d in backtest._days(m, bars) if m.session_for_day(d) and m.session_for_day(d)[1] <= now][-days:]
    cut = int(len(sessions) * 0.7)
    grid = json.loads(grid_json)
    keys = sorted(grid)
    combos = list(itertools.product(*(grid[k] for k in keys)))

    def one(combo):
        q = dict(p)
        for k, v in zip(keys, combo):
            if k.startswith("brain."):
                q["brain"] = dict(q.get("brain") or {}, **{k[6:]: v})
            else:
                q[k] = v
        res = []
        for part in (sessions[:cut], sessions[cut:]):
            tr = backtest.run(m, bars, q, part)
            st_ = stats(tr)
            days_ = {}
            for t in tr:
                days_[t["exit_time"][:7]] = days_.get(t["exit_time"][:7], 0.0) + t["pnl"]
            res.append("n=%3d win=%4.0f%% ret=%6.2f%% avgR=%6.3f PF=%s" % (
                st_["trades"], st_["win_rate"], sum(t["pnl"] for t in tr) / m.capital * 100, st_["avg_r"], st_["profit_factor"]) + " " + " ".join(
                    "%s:%+.0f" % (k[5:], v) for k, v in sorted(days_.items())))
        return "[sweep %s] %s | old: %s | new: %s" % (name, " ".join("%s=%s" % kv for kv in zip(keys, combo)), res[0], res[1])

    import multiprocessing as mp
    global _SWEEP
    _SWEEP = one
    with mp.get_context("fork").Pool(min(len(combos), os.cpu_count() or 1)) as pool_:
        for line in pool_.imap(_sweep_one, combos):
            print(line)


def _commit_on_main(run, path, msg):
    """A commit with just this file on top of the newest main, built without touching the
    checkout. (Rebasing here once hit a conflict when two jobs published the same file, and
    the long-running loop could not publish again for the rest of its life.)"""
    if run("fetch", "-q", "--depth=1", "origin", "main").returncode:
        return None
    base = run("rev-parse", "FETCH_HEAD").stdout.strip()
    blob = run("hash-object", "-w", path).stdout.strip()
    idx = {"GIT_INDEX_FILE": os.path.join(ROOT, ".git", "publish-index")}
    run("read-tree", base, env=idx)
    run("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, os.path.relpath(path, ROOT)), env=idx)
    tree = run("write-tree", env=idx).stdout.strip()
    return run("commit-tree", tree, "-p", base, "-m", msg).stdout.strip() if tree else None


_BACKED_UP = set()


def publish(name):
    """Puts the dashboard's data on the `live` branch, where the page reads it directly.
    Main gets a backup copy once a day only: every push to main is a Vercel deployment, and
    the free plan allows 100 a day (publishing there every 15 minutes used them all up)."""
    from core.summary import upcoming_sessions
    name = pool_members(name)[0]  # one page per capital pool, kept by its first market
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
        with open(path) as f:
            old = json.load(f)
    except Exception:
        pass
    doc = {"published_at": now.isoformat(), "summary": summ, "backtest": store.read_json("backtest.json")}
    if m.pool and m.pool["markets"][0] == name:  # shared pool: the lead market's file shows the whole pool
        from core.summary import build_pool_summary
        parts, trades = {name: summ}, {name: store.read_lines("trades.jsonl")}
        for o in m.pool["markets"][1:]:
            om, ost = get_market(o, DATA_DIR), Store(DATA_DIR, o)
            s2 = ost.read_json("state.json")
            if not s2:
                continue
            parts[o] = build_summary(om, ost, s2, engine.effective_params(om, ost))
            parts[o]["about"] = om.config.get("about", "")
            trades[o] = ost.read_lines("trades.jsonl")
            doc["backtest_index"] = ost.read_json("backtest.json")
        doc["summary"] = summ = build_pool_summary(m.pool, parts, trades)
        if name == "india":
            from core import claude_brain, team, traffic
            summ["claude"] = cl = claude_brain.summary(DATA_DIR, now)
            summ["traffic"] = traffic.signal(
                trades, m.pool["capital"], {n: ((parts[n].get("lab") or {}).get("passed")) for n in parts}, cl["since"],
                {pp["id"] for n in parts for pp in parts[n]["open_positions"]})
            studies = {n: Store(DATA_DIR, n).read_json("study.json", {}) or {} for n in parts}
            summ["team"] = team.roster(parts, cl, studies, now)
            summ["study"] = {n: dict({k: v for k, v in x.items() if k not in ("setups", "model")}, setups_n=len(x.get("setups") or [])) for n, x in studies.items() if x}
    with open(path, "w") as f:
        json.dump(doc, f, separators=(",", ":"), default=str)
    if os.environ.get("ALGO_SERVER") != "1" and (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_REF_NAME") != "main"):
        # a research run on another branch must never push that branch's code to main
        print("[publish] wrote %s (only runs on main push it)" % path)
        return
    from core import live
    print("[publish] %s to live: %s" % (name, "ok" if live.push(ROOT, name + ".json", doc) else "failed"))
    try:
        age = (now - dt.datetime.fromisoformat(old["published_at"])).total_seconds() / 3600
    except Exception:
        age = 999
    if age < 20 or name in _BACKED_UP:
        return
    _BACKED_UP.add(name)
    run = lambda *a, env=None: subprocess.run(["git", "-C", ROOT] + list(a), capture_output=True, text=True,
                                              env=dict(os.environ, **(env or {})))
    run("config", "user.name", "algo-trade-bot")
    run("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    for i in range(5):
        sha = _commit_on_main(run, path, "dashboard data: %s %s" % (name, now.isoformat(timespec="minutes")))
        if sha and run("push", "-q", "origin", sha + ":refs/heads/main").returncode == 0:
            print("[publish] daily backup on main for %s" % name)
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
            bars = m.fetch_bars(m.symbols[:2], now, days=3)
            for s, b in bars.items():
                print("[%s] %s: %d bars, last %s close %s" % (n, s, len(b), b[-1].t.isoformat() if b else "-",
                                                             b[-1].c if b else "-"))
            if not bars:
                ok = False
                print("[%s] NO DATA" % n)
            if hasattr(m, "contracts"):
                for u in m.symbols:
                    rows = m.contracts(u)
                    r = m.underlyings[u]
                    print("[%s] %s option contracts: %d, next expiry %s, lot %s" % (
                        n, u, len(rows), r.get("_live_expiry"), r.get("_live_lot")))
                    if r.get("_live_expiry"):
                        k = "CE"
                        spot = bars[u][-1].c if bars.get(u) else None
                        if spot:
                            strike = round(spot / r["step"]) * r["step"]
                            q = m.option_quote(u, k, strike, r["_live_expiry"])
                            print("[%s] %s %s %s quote: %s" % (n, u, strike, k, q and q.get("ltp")))
            if n == "indexopt":  # extra facts for the Claude brain
                from core import claude_api
                from markets.india.intel import Intel
                it, cfg = Intel(m, DATA_DIR), claude_api.config()
                print("[indexopt] option chain NIFTY:", it.chain("NIFTY", now))
                print("[indexopt] FII/DII:", it.flows())
                print("[indexopt] heavyweights:", it.heavyweights(cfg["heavyweights"]))
                print("[indexopt] Claude key set: %s" % claude_api.has_key())
            for s, b in m.fetch_context(now, days=3).items():
                print("[%s] context %s: %d bars, last %s close %s" % (n, s, len(b), b[-1].t.isoformat(), b[-1].c))
        except Exception as e:
            ok = False
            print("[%s] FAILED: %r" % (n, e))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["tick", "auto", "loop", "review", "backtest", "verify", "publish", "sweep", "keeper", "lab", "nightly", "study", "book", "desk"])
    ap.add_argument("market", nargs="?", default="all")
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--every", type=float, default=60)
    ap.add_argument("--commit-every", type=float, default=10)
    ap.add_argument("--days", type=int, default=20)
    ap.add_argument("--grid", default="{}")
    a = ap.parse_args()
    if a.cmd == "verify":
        sys.exit(cmd_verify(a.market))
    if a.cmd == "keeper":
        cmd_keeper(a.minutes)
        return
    if a.cmd == "desk":
        cmd_desk(json.loads(a.grid).get("jobs"))
        return
    if a.cmd == "study":
        for n in markets(a.market):
            cmd_study(n, os.environ.get("OUT_DIR", "/tmp/study"))
        git_commit("study %s" % a.market)
        publish("india")
        return
    if a.cmd == "book":
        cmd_book(a.market, a.grid)
        return
    if a.cmd == "nightly":
        cmd_nightly(a.days if a.days != 20 else 80)
        git_commit("nightly india")
        publish("india")
        return
    if a.cmd == "lab":
        done = []
        for n in lab_markets(a.market):
            try:
                cmd_lab(n, a.days if a.days != 20 else 0)
                done.append(n)
            except Exception as e:
                print("[lab %s] failed: %r" % (n, e))
            git_commit("lab %s %s" % (n, dt.datetime.now(UTC).isoformat(timespec="minutes")))
        if any(n in pool_members("india") for n in done):
            try:
                cmd_nightly()
            except Exception as e:
                print("[nightly] failed: %r" % (e,))
            git_commit("nightly india %s" % dt.datetime.now(UTC).isoformat(timespec="minutes"))
        pubs = []
        for n in done:
            if pool_members(n)[0] not in pubs:
                pubs.append(pool_members(n)[0])
        for n in pubs:
            try:
                publish(n)
            except Exception as e:
                print("[publish] %s failed: %r" % (n, e))
        return
    for n in markets(a.market):
        if a.cmd == "tick":
            cmd_tick(n)
        elif a.cmd == "auto":
            cmd_auto(n, a.minutes)
        elif a.cmd == "loop":
            cmd_loop(n, a.minutes, a.every, a.commit_every)
        elif a.cmd == "review":
            cmd_review(n)
        elif a.cmd == "backtest":
            cmd_backtest(n, a.days)
        elif a.cmd == "sweep":
            cmd_sweep(n, a.days, a.grid)
        elif a.cmd == "publish":
            publish(n)
    if a.cmd in ("tick", "auto", "review", "backtest", "loop"):
        git_commit("%s %s %s" % (a.market, a.cmd, dt.datetime.now(UTC).isoformat(timespec="minutes")))
        pubs = []
        for n in markets(a.market):
            if pool_members(n)[0] not in pubs:
                pubs.append(pool_members(n)[0])
        for n in pubs:
            try:
                publish(n)
            except Exception as e:
                print("[publish] %s failed: %r" % (n, e))


if __name__ == "__main__":
    main()
