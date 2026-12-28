"""After the close (India): learn from the day, one small tested step at a time.

1. Score today's Claude final checks on the real candles that followed, skips
   included, so we can see whether the brain helps or just says no.
2. Claude reviews the day and proposes up to 3 experiments from a fixed list
   (no key / cap hit: the list is walked through in order instead).
3. Each experiment is backtested candle by candle on many setups, in 4 time
   blocks. It is adopted only if it helped in at least 2 of the 3 older blocks
   AND in the newest one, by a real margin, and at most once every 5 days.
   Lessons are notes, never rules: only step 3 can change a setting.

No experiment can touch risk, position size, loss limits, the breaker or the gate.
"""

from __future__ import annotations

import datetime as dt
import multiprocessing as mp
import os

from . import backtest, claude_api, claude_brain, lab
from .bars import completed
from .engine import effective_params
from .exits import step_exit

SPACE = {
    "common": {
        "no_entries_first_min": [15, 30, 45, 60], "no_entries_last_min": [75, 90, 120, 150],
        "max_hold_minutes": [60, 90, 120, 180], "partial_r": [0.7, 1.0, 1.5],
        "rsi_exhaust": [0, 20, 25, 30], "require_trend_agree": [False, True],
        "structure_stop": [False, True], "liquidity_target": [False, True], "min_target_r": [1.2, 1.3, 1.5, 2.0],
    },
    "indexopt": {"min_stop_pct": [0.12, 0.2, 0.25, 0.35], "opt_trail_atr": [1.0, 1.5, 2.0, 2.5]},
    "india": {"min_stop_pct": [0.5, 0.7, 1.0]},
}
SETUPS = {"indexopt": lab.SETUPS, "india": ("smart", "vwap_revert", "orb", "inside_bar")}
MIN_TRADES, MIN_GAIN_R, COOLDOWN_DAYS = 60, 0.05, 5

_S = {"type": "string"}
REVIEW_SCHEMA = claude_brain._obj(
    summary=_S, mistakes={"type": "array", "items": _S}, lessons={"type": "array", "items": _S},
    experiments={"type": "array", "items": claude_brain._obj(market=_S, param=_S, value=_S, why=_S)})


def space(name):
    return dict(SPACE["common"], **SPACE.get(name, {}))


# --- 1. were the checks any good? ---------------------------------------------------
def score_checks(checks, bars_by_market, params, markets, done):
    """R each checked trade would have made on the rule's own stop and target, before costs."""
    out = []
    for c in checks:
        key = c["t"] + "|" + c["symbol"]
        m = markets.get(c["market"])
        if key in done or m is None:
            continue
        t0 = dt.datetime.fromisoformat(c["t"])
        sess = m.session_for_day(t0.astimezone(m.tz).date())
        after = [b for b in bars_by_market[c["market"]].get(c["symbol"], []) if sess and t0 <= b.t < sess[1]]
        if not after:
            continue
        pos = {"side": c["side"], "entry": c["entry"], "stop": c["rule_stop"], "initial_stop": c["rule_stop"],
               "target": c["rule_target"], "opened_at": c["t"], "trail_atr": 0.0}
        hit = None
        for b in after:
            hit = step_exit(pos, b, params[c["market"]], 0.0, sess[1])
            if hit:
                break
        px = hit[0] if hit else after[-1].c
        d = abs(c["entry"] - c["rule_stop"])
        if d <= 0:
            continue
        out.append({"key": key, "t": c["t"], "symbol": c["symbol"], "side": c["side"], "take": c["take"],
                    "confidence": c["confidence"], "r": round((px - c["entry"]) * (1 if c["side"] == "long" else -1) / d, 2),
                    "end": hit[1] if hit else "close"})
    return out


def check_score(rows):
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    took, skip = [r["r"] for r in rows if r["take"]], [r["r"] for r in rows if not r["take"]]
    return {"took": len(took), "took_avg_r": avg(took), "skipped": len(skip), "skipped_avg_r": avg(skip)}


# --- 2. which experiments --------------------------------------------------------------
def valid(name, param, value, p):
    """The proposal as (param, typed value), or None if it is not on the list or changes nothing."""
    for v in space(name).get(param, []):
        if str(v).lower() == str(value).strip().lower() and p.get(param) != v:
            return param, v
    return None


def rotation(name, p, day, n):
    """Deterministic experiments: walk through the whole list, n per night."""
    todo = [(k, v) for k, vs in sorted(space(name).items()) for v in vs if p.get(k) != v]
    if not todo:
        return []
    i = day.toordinal() * n
    return [todo[(i + j) % len(todo)] for j in range(min(n, len(todo)))]


# --- 3. test and maybe adopt ---------------------------------------------------------------
_JOB = {}


def _run_one(i):
    q = _JOB["runs"][i]
    try:
        return [(t["exit_time"], t["r"]) for t in backtest.run(_JOB["m"], _JOB["bars"], q, _JOB["sessions"])]
    except Exception as e:
        print("[nightly] backtest failed: %r" % (e,))
        return None


def compare(market, bars, p, sessions, changes, setups=None):
    """Average R per trade in 4 time blocks for the current settings and each change,
    pooled over several setups so one lucky setup cannot decide."""
    setups = setups or SETUPS.get(market.name, lab.SETUPS)
    # drawdown brakes off: a paused backtest would hide the later blocks
    base = dict(p, entries_paused=False, brain=dict(p.get("brain") or {}, drawdown_cut_pct=[50.0, 60.0]))
    variants = [{}] + [{k: v} for k, v in changes]
    runs = [dict(base, setup=s, **dict({} if s in ("smart", "orb") else {"min_volume_x": 0}, **ch))
            for ch in variants for s in setups]
    _JOB.update(m=market, bars=bars, sessions=sessions, runs=runs)
    with mp.get_context("fork").Pool(min(len(runs), os.cpu_count() or 1)) as pool:
        res = pool.map(_run_one, range(len(runs)))
    cuts = [sessions[len(sessions) * k // 4] for k in (1, 2, 3)]
    out = []
    for i in range(len(variants)):
        part = res[i * len(setups):(i + 1) * len(setups)]
        if any(r is None for r in part):
            out.append(None)
            continue
        blocks = [[], [], [], []]
        for t, r in (x for rs in part for x in rs):
            d = dt.datetime.fromisoformat(t).astimezone(market.tz).date()
            blocks[sum(d >= c for c in cuts)].append(r)
        allr = [r for b in blocks for r in b]
        out.append({"n": len(allr), "avg_r": round(sum(allr) / len(allr), 3) if allr else 0.0,
                    "blocks": [round(sum(b) / len(b), 3) if b else None for b in blocks]})
    return out


def better(base, new):
    """Helped in >= 2 of the 3 older blocks, in the newest block, and overall by a margin."""
    if not base or not new or new["n"] < MIN_TRADES or new["avg_r"] < base["avg_r"] + MIN_GAIN_R:
        return False
    up = [b is not None and n is not None and n > b for b, n in zip(base["blocks"], new["blocks"])]
    return sum(up[:3]) >= 2 and up[3]


def experiment(market, store, bars, p, sessions, changes, why, now, log=print):
    if not changes or len(sessions) < 24:
        return []
    res = compare(market, bars, p, sessions, changes)
    learned = store.read_json("params.json", {}) or {}
    last = learned.get("nightly_at")
    free = not last or (now - dt.datetime.fromisoformat(last)).total_seconds() >= COOLDOWN_DAYS * 86400
    good = [i for i in range(len(changes)) if better(res[0], res[i + 1])]
    pick = max(good, key=lambda i: res[i + 1]["avg_r"]) if good and free else None
    out = []
    for i, (k, v) in enumerate(changes):
        r = res[i + 1]
        verdict = "adopted" if i == pick else "passed, waiting" if i in good else "rejected"
        out.append({"market": market.name, "param": k, "from": p.get(k), "to": v, "why": why.get(k, ""), "verdict": verdict,
                    "before_avg_r": res[0] and res[0]["avg_r"], "after_avg_r": r and r["avg_r"], "trades": r and r["n"]})
        log("[nightly %s] %s %s -> %s: avg R %s -> %s, %s" % (market.name, k, p.get(k), v, res[0] and res[0]["avg_r"],
                                                             r and r["avg_r"], verdict))
    if pick is not None:
        k, v = changes[pick]
        ver = learned.get("version", 0) + 1
        store.write_json("params.json", {"version": ver, "updated": now.isoformat(), "nightly_at": now.isoformat(),
                                         "params": dict(learned.get("params", {}), **{k: v})})
        store.append("learning_log.jsonl", {"t": now.isoformat(), "version": ver, "applied": ["%s: %s -> %s" % (k, p.get(k), v)],
                                            "notes": ["nightly walk-forward: avg R %.3f -> %.3f" % (
                                                res[0]["avg_r"], res[pick + 1]["avg_r"])]})
    return out


def _whatif(data_dir, day):
    """The night desk's replay of the day's signals, when it is ready (core/whatif.py)."""
    from .store import Store
    w = Store(data_dir, "desk").read_json("whatif.json") or {}
    return {k: w[k] for k in ("rows", "day", "sessions", "total")} if w.get("date") == day.isoformat() else None


# --- the job ------------------------------------------------------------------------------
def run(data_dir, markets, stores, now, days=80, log=print, client=None):
    """markets/stores: {"india": .., "indexopt": ..}. At most once per session date."""
    f = claude_api.folder(data_dir)
    old = f.read_json("nightly.json", {}) or {}
    bars = {n: m.fetch_all(m.symbols, now, days=days) for n, m in markets.items()}
    params = {n: effective_params(m, stores[n]) for n, m in markets.items()}
    sessions = {n: [d for d in backtest._days(m, bars[n]) if m.session_for_day(d) and m.session_for_day(d)[1] <= now][-days:]
                for n, m in markets.items()}
    latest = max((s[-1] for s in sessions.values() if s), default=None)
    if latest is None or old.get("date") == latest.isoformat():
        log("[nightly] nothing new to review")
        return old
    closed = {n: {s: completed(b, now, 5) for s, b in bars[n].items()} for n in markets}
    live = f.read_json("live.json", {}) or {}
    seen = f.read_lines("check_results.jsonl")
    new = score_checks(live.get("checks", []), closed, params, markets, {r["key"] for r in seen})
    for r in new:
        f.append("check_results.jsonl", r)

    trades = {n: [t for t in s.read_lines("trades.jsonl") if t["exit_time"][:10] == latest.isoformat()]
              for n, s in stores.items()}
    is_today = lambda st: (st.get("day") or {}).get("date") == latest.isoformat()
    states = {n: s.read_json("state.json", {}) or {} for n, s in stores.items()}
    pay = {"task": "Review this paper-trading session like a strict trading coach. summary: 2-3 short lines. mistakes: at most 3, "
                   "with facts from the data. lessons: at most 3, each a testable observation, not a rule. experiments: at most 3 "
                   "setting changes from allowed_experiments that the evidence supports; they will be backtested before any use. "
                   "With few or no trades say so plainly and do not invent lessons.",
           "date": latest.isoformat(),
           "trades": [{k: t.get(k) for k in ("symbol", "side", "entry", "exit", "reason", "pnl", "fees", "r", "entry_time", "exit_time")}
                      | {k: (t.get("features") or {}).get(k) for k in ("setup", "score", "rsi", "regime", "option", "claude")}
                      for ts in trades.values() for t in ts],
           "signals_skipped": {n: s["day"].get("signals_skipped") for n, s in states.items() if is_today(s)},
           "what_if_all_signals_had_been_taken": _whatif(data_dir, latest),
           "gate": {n: (s.get("gate") or {}).get("why") or (s.get("gate") or {}).get("active") for n, s in states.items()},
           "plan": live.get("plan") if (live.get("plan") or {}).get("date") == latest.isoformat() else None,
           "claude_checks_with_result": new, "check_record_so_far": check_score(seen + new),
           "index_days": {k: claude_brain._days(b, markets[n].tz, 5) for n in markets for k, b in closed[n].items()
                          if k.startswith("@")},
           "past_lessons": [x["text"] for x in (old.get("lessons") or [])[-6:]],
           "allowed_experiments": {n: {k: {"now": params[n].get(k), "options": v} for k, v in space(n).items()} for n in markets}}
    ans, err = claude_api.ask(data_dir, "review", claude_brain.SYSTEM, pay, REVIEW_SCHEMA, now, writer="nightly", client=client, log=log)
    ans = ans or {}
    exps = []
    for n, m in markets.items():
        ch, why = [], {}
        for e in ans.get("experiments", [])[:3]:
            v = valid(n, e["param"], e["value"], params[n]) if e["market"] == n else None
            if v and v[0] not in why:
                ch.append(v)
                why[v[0]] = e["why"][:200]
        from .nightdesk import candidates
        for k, v, w in candidates(data_dir, n):  # what the night desk found on older markets, tested again here
            c = valid(n, k, v, params[n])
            if c and k not in why and len(ch) < 3:
                ch.append(c)
                why[k] = w
        for k, v in rotation(n, params[n], latest, 2):  # keep exploring, with or without Claude
            if k not in why and len(ch) < 3:
                ch.append((k, v))
                why[k] = "routine test"
        try:
            exps += experiment(m, stores[n], bars[n], params[n], sessions[n], ch, why, now, log)
        except Exception as e:
            log("[nightly %s] experiments failed: %r" % (n, e))
    out = {"at": now.isoformat(), "date": latest.isoformat(), "summary": ans.get("summary"), "why_no_review": err,
           "mistakes": ans.get("mistakes", [])[:3],
           "lessons": ((old.get("lessons") or []) + [{"date": latest.isoformat(), "text": x[:240]} for x in ans.get("lessons", [])[:3]])[-20:],
           "experiments": exps, "check_score": check_score(seen + new)}
    f.write_json("nightly.json", out)
    return out
