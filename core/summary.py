"""Stats and the per-market summary.json the dashboard reads."""

from __future__ import annotations


def stats(trades):
    n = len(trades)
    if not n:
        return {"trades": 0, "wins": 0, "win_rate": 0.0, "pnl": 0.0, "avg_r": 0.0, "profit_factor": None,
                "avg_win": 0.0, "avg_loss": 0.0, "expectancy": 0.0}
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gw = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in losses)
    pnl = sum(t["pnl"] for t in trades)
    return {
        "trades": n,
        "wins": len(wins),
        "win_rate": round(len(wins) / n * 100, 2),
        "pnl": round(pnl, 2),
        "avg_r": round(sum(t.get("r", 0) for t in trades) / n, 4),
        "profit_factor": round(gw / gl, 3) if gl > 0 else None,
        "avg_win": round(gw / len(wins), 2) if wins else 0.0,
        "avg_loss": round(-gl / len(losses), 2) if losses else 0.0,
        "expectancy": round(pnl / n, 2),
    }


def max_drawdown(points):
    peak = None
    mdd = 0.0
    for v in points:
        peak = v if peak is None or v > peak else peak
        if peak:
            mdd = max(mdd, (peak - v) / peak * 100)
    return round(mdd, 3)


def group(trades, keyfn):
    out = {}
    for t in trades:
        k = keyfn(t)
        if k is None:
            continue
        out.setdefault(str(k), []).append(t)
    return {k: stats(v) for k, v in sorted(out.items())}


def _downsample(points, n=400):
    if len(points) <= n:
        return points
    stride = len(points) / n
    out = [points[int(i * stride)] for i in range(n)]
    out[-1] = points[-1]
    return out


def _bp(params):
    from .brain import brain_params
    return brain_params(params)


def upcoming_sessions(market, now_iso=None, n=8):
    """Next sessions (open/close ISO) from today, using the market's own calendar."""
    import datetime as dt
    now = dt.datetime.fromisoformat(now_iso) if now_iso else dt.datetime.now(dt.timezone.utc)
    out = []
    day = now.astimezone(market.tz).date()
    for i in range(14):
        if len(out) >= n:
            break
        try:
            sess = market.session_for_day(day + dt.timedelta(days=i))
        except Exception:
            sess = None
        if sess and sess[1] > now - dt.timedelta(days=1):
            out.append({"open": sess[0].isoformat(), "close": sess[1].isoformat()})
    return out


def _shadow(store):
    from .shadow import stats
    try:
        return stats(store, days=10)
    except Exception:
        return {}


def _lab_brief(store):
    lab = store.read_json("lab.json", {}) or {}
    if not lab:
        return None
    keep = ("ran_at", "sessions", "from", "to", "train", "test", "candidates", "oos", "checks", "passed",
            "pick_label", "best_recent", "folds", "probation")
    out = {k: lab.get(k) for k in keep}
    out["leaderboard"] = (lab.get("leaderboard") or [])[:10]
    return out


def _plan(market, pos, params, when):
    """What the open-trades table shows: stop and target as prices, and the money if either is
    hit (charges included). The playbook has no fixed target (it trails), so its placeholder
    50R away is not shown: the target is the premium at which the first half goes out."""
    stop, goal, sp = pos["stop"], pos["target"], pos.get("spot")
    params = dict(params, partial_r=pos.get("partial_r", params.get("partial_r")))  # what the trade was opened with
    if sp:
        import datetime as dt
        from . import options
        t = dt.datetime.fromisoformat(when or pos["opened_at"])
        if sp["stop"] != sp["initial_stop"]:  # the trailing stop moves on the index
            stop = max(stop, options.prem_now(pos, sp["stop"], t, market.tz))
        if abs(sp["target"] - sp["entry"]) >= 10 * abs(sp["entry"] - sp["initial_stop"]):
            lvl = options.partial_level(pos, params)
            goal = None if lvl is None else options.prem_now(pos, lvl, t, market.tz)

    def money(px, spot):
        q = pos["qty"]
        if sp:
            px, fees = options.exit_cost(market, pos, q, px, spot, t)
        else:
            fees = market.fees("sell" if pos["side"] == "long" else "buy", q, px)
        return round(market.pnl(pos["symbol"], pos["side"], q, pos["entry"], px) - fees - pos.get("entry_fees", 0.0), 2)
    return {"stop": round(stop, 4), "target": goal and round(goal, 4), "if_stop": money(stop, sp and sp["stop"]),
            "if_target": None if goal is None else money(goal, sp and (options.partial_level(pos, params) or sp["target"])),
            "trails": bool(sp and pos["target"] != goal)}


def build_summary(market, store, state, params):
    trades = store.read_lines("trades.jsonl")
    eq = store.read_lines("equity.jsonl")
    daily = {}
    for t in trades:
        d = t["exit_time"][:10]
        daily[d] = daily.get(d, 0.0) + t["pnl"]
    curve = [{"t": e["t"], "equity": e["equity"]} for e in eq]
    if curve:  # start the chart at the starting capital so it has a baseline from the first run
        curve.insert(0, {"t": curve[0]["t"], "equity": state["capital"]})
    learning = store.read_lines("learning_log.jsonl")[-10:]
    positions = []
    in_use = unreal = 0.0
    for pos in state["positions"].values():
        px = pos.get("last_price", pos["entry"])
        u = market.pnl(pos["symbol"], pos["side"], pos["qty"], pos["entry"], px)
        n = market.notional(pos["symbol"], pos["qty"], pos["entry"])
        in_use += n
        unreal += u
        q = dict(pos)
        q.update(unrealized=round(u, 2), notional=round(n, 2), **_plan(market, pos, params, state.get("last_tick")))
        positions.append(q)
    lev = float(params.get("leverage", 1.0) or 1.0)
    return {
        "sessions": upcoming_sessions(market, state.get("last_tick")),
        "brain": state.get("brain"),
        "plan": state.get("plan"),
        "gate": state.get("gate"),
        "health": state.get("health"),
        "news": state.get("news"),
        "decisions": (state.get("day") or {}).get("decisions", []),
        "shadow": _shadow(store),
        "lab": _lab_brief(store),
        "week": state.get("week"),
        "weekly_goal_pct": _bp(params).get("weekly_goal_pct"),
        "daily_target_pct": _bp(params).get("daily_target_pct"),
        "by_regime": group(trades, lambda t: t.get("features", {}).get("regime")),
        "schedule": market.config.get("schedule_text", ""),
        "about": market.config.get("about", ""),
        "leverage": lev,
        "capital_in_use": round(in_use, 2),
        "margin_in_use": round(in_use / lev, 2),
        "unrealized": round(unreal, 2),
        "realized_total": round(state["balance"] - state["capital"], 2),
        "market": market.name,
        "currency": market.currency,
        "broker": market.broker.name,
        "capital": state["capital"],
        "started": state.get("started"),  # when this paper account was last reset
        "equity": state.get("equity", state["balance"]),
        "balance": state["balance"],
        "return_pct": round((state.get("equity", state["balance"]) / state["capital"] - 1) * 100, 3),
        "max_drawdown_pct": max_drawdown([e["equity"] for e in eq]),
        "updated": state.get("last_tick"),
        "stats": stats(trades),
        "by_symbol": group(trades, lambda t: t["symbol"]),
        "by_hour": group(trades, lambda t: t.get("features", {}).get("hour")),
        "by_setup": group(trades, lambda t: "%s-%s" % (t.get("features", {}).get("setup"), t["side"])),
        "by_reason": group(trades, lambda t: t["reason"]),
        "daily_pnl": [{"date": k, "pnl": round(v, 2)} for k, v in sorted(daily.items())],
        "equity_curve": _downsample(curve),
        "open_positions": positions,
        "recent_trades": trades[-50:][::-1],
        "today": {k: v for k, v in state.get("day", {}).items() if k != "seen_signals"},
        "params_version": params.get("_version", 0),
        "params": {k: v for k, v in params.items() if not k.startswith("_")},
        "learning": learning,
    }


def build_pool_summary(pool, parts, trades_by_market, backtests=None):
    """One dashboard view for a shared capital pool (e.g. India stocks + index
    F&O). parts: {market: its own build_summary()}, trades_by_market: {market: [trades]}."""
    names = [n for n in pool["markets"] if n in parts]
    lead = parts[names[0]]
    cap = float(pool["capital"])
    pnl = {n: parts[n]["equity"] - parts[n]["capital"] for n in names}
    trades = sorted((dict(t, book=n) for n in names for t in trades_by_market.get(n, [])), key=lambda t: t["exit_time"])
    # merged equity curve: capital + each member's last known P&L at every time point
    pts = sorted({p["t"] for n in names for p in parts[n].get("equity_curve", [])})
    last = {n: 0.0 for n in names}
    curves = {n: sorted(parts[n].get("equity_curve", []), key=lambda p: p["t"]) for n in names}
    idx = {n: 0 for n in names}
    curve = []
    for t in pts:
        for n in names:
            c = curves[n]
            while idx[n] < len(c) and c[idx[n]]["t"] <= t:
                last[n] = c[idx[n]]["equity"] - parts[n]["capital"]
                idx[n] += 1
        curve.append({"t": t, "equity": round(cap + sum(last.values()), 2)})
    daily = {}
    for t in trades:
        daily[t["exit_time"][:10]] = daily.get(t["exit_time"][:10], 0.0) + t["pnl"]
    opens = []
    for n in names:
        for pos in parts[n].get("open_positions", []):
            opens.append(dict(pos, book=n))
    equity = cap + sum(pnl.values())
    out = dict(lead)
    out.update({
        "pool": {"label": pool.get("label"), "capital": cap, "markets": names,
                 "members": {n: {"pnl": round(pnl[n], 2), "trades": parts[n]["stats"]["trades"],
                                 "open": len(parts[n].get("open_positions", [])),
                                 "in_use": round(parts[n].get("margin_in_use", 0.0), 2)} for n in names}},
        "capital": cap,
        "equity": round(equity, 2),
        "balance": round(cap + sum(parts[n]["balance"] - parts[n]["capital"] for n in names), 2),
        "return_pct": round((equity / cap - 1) * 100, 3) if cap else 0.0,
        "unrealized": round(sum(parts[n].get("unrealized", 0.0) for n in names), 2),
        "capital_in_use": round(sum(parts[n].get("capital_in_use", 0.0) for n in names), 2),
        "margin_in_use": round(sum(parts[n].get("margin_in_use", 0.0) for n in names), 2),
        "realized_total": round(sum(parts[n].get("realized_total", 0.0) for n in names), 2),
        "stats": stats(trades),
        "by_symbol": group(trades, lambda t: (t.get("features") or {}).get("option", t["symbol"]).split(" ")[0]),
        "by_reason": group(trades, lambda t: t["reason"]),
        "by_regime": group(trades, lambda t: (t.get("features") or {}).get("regime")),
        "by_book": group(trades, lambda t: "Index F&O" if t["book"] != names[0] else "Stocks"),
        "daily_pnl": [{"date": k, "pnl": round(v, 2)} for k, v in sorted(daily.items())],
        "equity_curve": _downsample(curve),
        "max_drawdown_pct": max_drawdown([c["equity"] for c in curve]),
        "open_positions": opens,
        "recent_trades": trades[-50:][::-1],
        "updated": max(filter(None, [parts[n].get("updated") for n in names]), default=None),
        "learning": sorted(sum([parts[n].get("learning", []) for n in names], []), key=lambda e: e.get("t", "")),
        "today": {"trades": sum((parts[n].get("today") or {}).get("trades", 0) for n in names),
                  "halted": "; ".join(filter(None, [(parts[n].get("today") or {}).get("halted") for n in names])) or None},
    })
    for n in names[1:]:
        out["index_plan"] = parts[n].get("plan")
        out["index_brain"] = parts[n].get("brain")
        out["index_params"] = parts[n].get("params")
        out["index_about"] = parts[n].get("about")
        out["index_gate"] = parts[n].get("gate")
        out["index_health"] = parts[n].get("health")
        out["index_lab"] = parts[n].get("lab")
        out["index_decisions"] = parts[n].get("decisions")
        out["index_shadow"] = parts[n].get("shadow")
    return out
