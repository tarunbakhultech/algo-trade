"""Strategy Lab: walk-forward testing of documented intraday strategies.

Runs when markets are closed (lab.yml, every night + weekends). For each market:

1. Backtest every candidate (setup x a few variants) on all recent sessions
   with the real cost model, risk rules and index context.
2. Walk forward: on each fold, pick the best candidate on the previous
   `train` sessions only, then record how it did on the NEXT `test` sessions
   (days it never saw). Repeat, rolling forward. Only those unseen-day results
   count.
3. PASS only if the unseen days together show enough trades, profit factor
   >= min_pf, a profit, most folds positive and a small drawdown.
4. If PASS, the candidate that is best on the latest `train` sessions is
   promoted to live. If FAIL, the market stays in watch-only mode.

Plus a drawdown circuit breaker: if a pool falls max_drawdown_pct below its
peak, new entries stop until a NEW lab run passes. Nothing here promises
profit; it only stops the bot from trading ideas that do not hold up.
"""

from __future__ import annotations

import datetime as dt

SETUPS = ("smart", "orb", "vwap_trend", "vwap_revert", "rsi2", "ema_pullback", "inside_bar", "engulf_level")


def candidates(base):
    out = []
    for s in SETUPS:
        for rc in ((False,) if s in ("engulf_level", "vwap_revert") else (False, True)):
            for st in (1.0, 1.5):
                c = {"setup": s, "require_candle": rc, "stop_atr": st}
                if s not in ("smart", "orb"):
                    c["min_volume_x"] = 0
                out.append(c)
    return out


def label(c):
    parts = [c["setup"]]
    if c.get("require_candle"):
        parts.append("+candle")
    parts.append("stop %.1fATR" % c["stop_atr"])
    return " ".join(parts)


def _stats(trades, capital):
    n = len(trades)
    gw = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gl = -sum(t["pnl"] for t in trades if t["pnl"] < 0)
    pnl = gw - gl
    eq = peak = capital
    dd = 0.0
    for t in sorted(trades, key=lambda t: t["exit_time"]):
        eq += t["pnl"]
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / capital * 100)
    return {"trades": n, "pnl": round(pnl, 2), "return_pct": round(pnl / capital * 100, 3),
            "pf": round(gw / gl, 3) if gl > 0 else (99.0 if gw > 0 else 0.0),
            "win_rate": round(sum(1 for t in trades if t["pnl"] > 0) / n * 100, 1) if n else 0.0,
            "max_dd_pct": round(dd, 3)}


def _score(st, min_n):
    if st["trades"] < min_n:
        return None
    return st["return_pct"] * min(st["pf"], 3.0)


def walk_forward(market, bars, base_p, sessions, run, train=15, test=5, rules=None, log=print):
    """run(market, bars, params, sessions) -> trades. Returns the lab report dict."""
    r = {"min_trades": 15, "min_pf": 1.2, "min_pos_folds": 0.6, "max_dd_pct": 6.0, "min_train_trades": 4}
    r.update(rules or {})
    cap = market.capital
    cands = candidates(base_p)
    day_of = lambda t: dt.datetime.fromisoformat(t["exit_time"]).astimezone(market.tz).date()
    by_cand = []
    for c in cands:
        try:
            tr = run(market, bars, dict(base_p, **c), sessions)
        except Exception as e:  # one broken idea must not stop the lab
            log("[lab] %s failed: %r" % (label(c), e))
            tr = []
        days = {}
        for t in tr:
            days.setdefault(day_of(t), []).append(t)
        by_cand.append((c, tr, days))
        st = _stats(tr, cap)
        log("[lab %s] %-34s n=%3d ret=%7.2f%% PF=%5.2f dd=%5.2f%%" % (
            market.name, label(c), st["trades"], st["return_pct"], st["pf"], st["max_dd_pct"]))

    def window(days_map, ds):
        return [t for d in ds for t in days_map.get(d, [])]

    folds, oos = [], []
    i = train
    while i < len(sessions):
        tr_days, te_days = sessions[i - train:i], sessions[i:i + test]
        best = None
        for c, _, dm in by_cand:
            sc = _score(_stats(window(dm, tr_days), cap), r["min_train_trades"])
            if sc is not None and sc > 0 and (best is None or sc > best[0]):
                best = (sc, c, dm)
        if best:
            got = window(best[2], te_days)
            oos += got
            folds.append({"from": te_days[0].isoformat(), "to": te_days[-1].isoformat(), "pick": label(best[1]),
                          "test": _stats(got, cap)})
        else:
            folds.append({"from": te_days[0].isoformat(), "to": te_days[-1].isoformat(), "pick": None,
                          "test": _stats([], cap)})
        i += test
    o = _stats(oos, cap)
    traded = [f for f in folds if f["test"]["trades"]]
    pos = sum(1 for f in traded if f["test"]["pnl"] > 0)
    o["folds"] = len(folds)
    o["folds_traded"] = len(traded)
    o["folds_positive"] = pos
    checks = {
        "enough trades (>= %d)" % r["min_trades"]: o["trades"] >= r["min_trades"],
        "profit factor >= %.2f" % r["min_pf"]: o["pf"] >= r["min_pf"],
        "made money on unseen days": o["pnl"] > 0,
        "%.0f%%+ of test windows positive" % (r["min_pos_folds"] * 100): bool(traded) and pos / len(traded) >= r["min_pos_folds"],
        "drawdown <= %.1f%%" % r["max_dd_pct"]: o["max_dd_pct"] <= r["max_dd_pct"],
    }
    passed = all(checks.values())
    last = sessions[-train:]
    pick = None
    for c, _, dm in by_cand:
        sc = _score(_stats(window(dm, last), cap), r["min_train_trades"])
        if sc is not None and sc > 0 and (pick is None or sc > pick[0]):
            pick = (sc, c)
    cut = int(len(sessions) * 0.7)
    board = []
    for c, tr, dm in by_cand:
        st = _stats(tr, cap)
        st["recent"] = _stats(window(dm, sessions[cut:]), cap)
        board.append(dict(st, name=label(c)))
    board.sort(key=lambda x: -x["return_pct"])
    return {
        "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "sessions": len(sessions), "from": sessions[0].isoformat() if sessions else None,
        "to": sessions[-1].isoformat() if sessions else None,
        "train": train, "test": test, "candidates": len(cands),
        "oos": o, "checks": checks, "passed": bool(passed and pick),
        "pick": pick[1] if (passed and pick) else None, "pick_label": label(pick[1]) if (passed and pick) else None,
        "best_recent": label(pick[1]) if pick else None,
        "folds": folds, "leaderboard": board[:20],
    }


# --- live gate -----------------------------------------------------------------
def gate(market, store, state, p, log=print):
    """Applies the lab result and the drawdown breaker to the params used for NEW
    entries. Returns p (possibly with entries_paused / promoted setup)."""
    if not p.get("lab_gate"):
        return p
    lab = store.read_json("lab.json", {}) or {}
    now = dt.datetime.now(dt.timezone.utc)
    p = dict(p)
    fresh = False
    if lab.get("ran_at"):
        fresh = (now - dt.datetime.fromisoformat(lab["ran_at"])).total_seconds() < p.get("lab_max_age_h", 96) * 3600
    # drawdown breaker on the whole pool
    from . import pool
    o_pnl, _ = pool.others(market, store)
    cap = float(getattr(market, "capital", 0) or state.get("capital") or 1)
    eq = state.get("equity", state.get("balance", cap)) + o_pnl
    br = state.get("breaker")
    if br and lab.get("passed") and fresh and lab["ran_at"] > br["at"]:
        log("[%s] breaker reset: a new lab run passed" % market.name)
        state.pop("breaker", None)
        state["pool_peak"] = eq
        br = None
    state["pool_peak"] = max(state.get("pool_peak") or cap, eq)
    dd = (state["pool_peak"] - eq) / cap * 100
    if not br and dd >= p.get("max_drawdown_pct", 6.0):
        br = state["breaker"] = {"at": now.isoformat(), "dd_pct": round(dd, 2),
                                 "why": "pool %.1f%% below its peak" % dd}
        log("[%s] CIRCUIT BREAKER: %s, no new trades until a new lab run passes" % (market.name, br["why"]))
    if br:
        p["entries_paused"] = True
        p["pause_why"] = "circuit breaker: %s; waiting for a new Strategy Lab pass" % br["why"]
    elif not lab:
        p["entries_paused"] = True
        p["pause_why"] = "Strategy Lab has not run yet"
    elif not fresh:
        p["entries_paused"] = True
        p["pause_why"] = "Strategy Lab result is old; waiting for tonight's run"
    elif not lab.get("passed"):
        p["entries_paused"] = True
        p["pause_why"] = "no strategy passed the walk-forward test (watch only)"
    else:
        p.update(lab["pick"])
        p["entries_paused"] = False
        p["lab_active"] = lab.get("pick_label")
    state["gate"] = {"paused": bool(p.get("entries_paused")), "why": p.get("pause_why"),
                     "active": p.get("lab_active"), "dd_pct": round(dd, 2), "breaker": br}
    return p
