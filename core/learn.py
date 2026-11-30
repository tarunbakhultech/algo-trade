"""Weekly "learning" review.

Two kinds of change are proposed, and a change is applied ONLY if it also
helps on data it was not chosen on (out-of-sample), so the bot does not just
memorise last week's noise:

1. Filters from the live paper journal: block a symbol, block an hour, raise
   the volume threshold. Rules are found on the oldest 70% of trades and must
   also improve the newest 30%.
2. Parameter tuning with the backtest: a small grid (stop, target, volume,
   opening range...) is scored on the older 70% of recent sessions; the best
   set must beat the current set on the newer 30% sessions by a margin.

Every review is written to learning_log.jsonl and review.md, applied or not.
Nothing here can promise profit; it only removes what has been measurably bad.
"""

from __future__ import annotations

import datetime as dt
import itertools

from . import backtest
from .bars import UTC
from .engine import effective_params
from .summary import group, stats
from .strategy import merged

DEFAULT_GRID = {
    "stop_atr": [1.0, 1.5, 2.0],
    "min_stop_pct": [0.25, 0.4, 0.6],
    "min_volume_x": [1.0, 1.5],
}


def deep_merge(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out
MIN_LIVE_TRADES = 20
MIN_RULE_TRADES = 5
OOS_MARGIN_R = 0.05


def _sum_r(ts):
    return sum(t.get("r", 0) for t in ts)


def mine_filters(trades, current):
    """Returns list of (description, param_update) that pass out-of-sample."""
    if len(trades) < MIN_LIVE_TRADES:
        return [], "only %d closed trades, need %d before filters are learned" % (len(trades), MIN_LIVE_TRADES)
    cut = int(len(trades) * 0.7)
    train, test = trades[:cut], trades[cut:]
    cands = []
    for sym in sorted({t["symbol"] for t in trades}):
        if sym not in current.get("blocked_symbols", []):
            cands.append(("block symbol %s" % sym, lambda t, s=sym: t["symbol"] == s,
                          {"blocked_symbols": sorted(set(current.get("blocked_symbols", [])) | {sym})}))
    for h in sorted({t.get("features", {}).get("hour") for t in trades} - {None}):
        if h not in current.get("blocked_hours", []):
            cands.append(("block hour %s" % h, lambda t, hh=h: t.get("features", {}).get("hour") == hh,
                          {"blocked_hours": sorted(set(current.get("blocked_hours", [])) | {h})}))
    for reg in sorted({t.get("features", {}).get("regime") for t in trades} - {None}):
        cands.append(("no trading in %s markets" % reg,
                      lambda t, rr=reg: t.get("features", {}).get("regime") == rr,
                      {"brain": {"regimes": {reg: {"trade": False}}}}))
    for sd in ("long", "short"):
        cands.append(("no %s trades" % sd, lambda t, x=sd: t["side"] == x,
                      {"allow_short": False} if sd == "short" else {}))
    for vx in (1.5, 2.0, 3.0):
        if vx > current.get("min_volume_x", 0):
            cands.append(("min volume x %.1f" % vx,
                          lambda t, v=vx: (t.get("features", {}).get("vol_x") or 99) < v, {"min_volume_x": vx}))
    accepted = []
    for desc, pred, upd in cands:
        if not upd:
            continue
        rem_train = [t for t in train if pred(t)]
        if len(rem_train) < MIN_RULE_TRADES or _sum_r(rem_train) >= 0:
            continue
        rem_test = [t for t in test if pred(t)]
        kept_test = [t for t in test if not pred(t)]
        if not rem_test or _sum_r(rem_test) >= 0 or len(kept_test) < 0.5 * len(test):
            continue
        accepted.append((desc + " (train R %.2f on %d, test R %.2f on %d)" % (
            _sum_r(rem_train), len(rem_train), _sum_r(rem_test), len(rem_test)), upd))
    return accepted, "%d candidate rules, %d passed out-of-sample" % (len(cands), len(accepted))


def tune(market, bars, current, grid=None, log=print):
    grid = grid or market.config.get("tune_grid") or DEFAULT_GRID
    days = backtest._days(market, bars)
    days = [d for d in days if market.session_for_day(d)]
    if len(days) < 8:
        return None, "only %d sessions of history, need 8" % len(days)
    cut = int(len(days) * 0.7)
    train_days, test_days = days[:cut], days[cut:]
    base_test = backtest.score(backtest.run(market, bars, current, test_days), min_trades=5)
    best, best_train = None, None
    keys = sorted(grid)
    for combo in itertools.product(*(grid[k] for k in keys)):
        cand = dict(current)
        cand.update(dict(zip(keys, combo)))
        sc = backtest.score(backtest.run(market, bars, cand, train_days))
        if sc is not None and (best_train is None or sc > best_train):
            best, best_train = cand, sc
    if best is None:
        return None, "no parameter set had enough trades in the training sessions"
    best_test = backtest.score(backtest.run(market, bars, best, test_days), min_trades=5)
    upd = {k: best[k] for k in keys if best[k] != current.get(k)}
    msg = "train %d sessions / test %d; best train avgR %.3f; test avgR best %s vs current %s" % (
        len(train_days), len(test_days), best_train,
        "n/a" if best_test is None else "%.3f" % best_test, "n/a" if base_test is None else "%.3f" % base_test)
    if not upd:
        return None, msg + "; current params already best"
    if best_test is None or best_test <= 0 or (base_test is not None and best_test < base_test + OOS_MARGIN_R):
        return None, msg + "; rejected (did not beat current out-of-sample)"
    return upd, msg + "; ACCEPTED"


def review(market, store, now=None, bars=None, log=print):
    now = now or dt.datetime.now(UTC)
    current = effective_params(market, store)
    version = current.pop("_version", 0)
    learned = store.read_json("params.json", {}) or {}
    overrides = dict(learned.get("params", {}))
    trades = store.read_lines("trades.jsonl")
    notes = []
    applied = []

    rules, note = mine_filters(trades, current)
    notes.append("filters: " + note)
    for desc, upd in rules:
        overrides = deep_merge(overrides, upd)
        current = deep_merge(current, upd)
        applied.append(desc)

    if bars is None:
        try:
            bars = market.fetch_bars(market.symbols, now, days=int(market.config.get("tune_days", 25)))
        except Exception as e:  # network trouble must not kill the review
            bars = {}
            notes.append("tuning skipped: could not fetch history (%s)" % e)
    if bars:
        upd, note = tune(market, bars, merged(current), log=log)
        notes.append("tuning: " + note)
        if upd:
            overrides = deep_merge(overrides, upd)
            applied.append("params " + ", ".join("%s=%s" % kv for kv in sorted(upd.items())))

    entry = {"t": now.isoformat(), "version": version + (1 if applied else 0), "applied": applied, "notes": notes,
             "live_stats": stats(trades)}
    if applied:
        store.write_json("params.json", {"version": version + 1, "updated": now.isoformat(), "params": overrides})
    store.append("learning_log.jsonl", entry)

    lines = ["# %s weekly review, %s" % (market.name, now.date().isoformat()), ""]
    s = stats(trades)
    lines.append("Closed paper trades: %d, win rate %.1f%%, P&L %.2f %s, avg R %.3f" % (
        s["trades"], s["win_rate"], s["pnl"], market.currency, s["avg_r"]))
    lines.append("")
    lines.append("## Changes applied" if applied else "## No changes applied")
    lines += ["- " + a for a in applied]
    lines.append("")
    lines.append("## Notes")
    lines += ["- " + n for n in notes]
    for title, fn in (("By symbol", lambda t: t["symbol"]), ("By hour", lambda t: t.get("features", {}).get("hour")),
                      ("By exit reason", lambda t: t["reason"])):
        g = group(trades, fn)
        if g:
            lines += ["", "## " + title, "", "| key | trades | win % | P&L | avg R |", "|---|---|---|---|---|"]
            lines += ["| %s | %d | %.1f | %.2f | %.3f |" % (k, v["trades"], v["win_rate"], v["pnl"], v["avg_r"])
                      for k, v in g.items()]
    with open(store.path("review.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    for n in notes + applied:
        log("[%s] %s" % (market.name, n))
    return entry
