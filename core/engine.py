"""The paper-trading loop shared by every market.

One `tick` = load state, fetch bars, manage open positions bar by bar, look
for new entries on the last completed bar, mark to market, save, rebuild the
dashboard summary. Safe to call every minute or every 15 minutes: exits walk
every bar since the last check, so a late wake-up still exits at the right
price. There is NO live-money order path anywhere in this repository.
"""

from __future__ import annotations

import datetime as dt
import uuid

from . import analysis, brain, claude_brain, manage, pool
from .bars import completed, UTC
from .exits import step_exit
from .indicators import atr
from .risk import allow_entry, note_decision, position_size, update_halts
from .strategy import find_signal, merged
from .summary import build_summary
from .timemachine import p_target_first


def effective_params(market, store):
    p = merged(market.params)
    learned = store.read_json("params.json", {}) or {}
    for k, v in learned.get("params", {}).items():
        if isinstance(v, dict) and isinstance(p.get(k), dict):
            from .learn import deep_merge
            p[k] = deep_merge(p[k], v)
        else:
            p[k] = v
    p["_version"] = learned.get("version", 0)
    return p


def new_state(market):
    return {
        "market": market.name,
        "capital": market.capital,
        "balance": market.capital,   # capital + realized P&L (net of fees)
        "positions": {},
        "day": {},
        "last_tick": None,
    }


def apply_capital_change(state, market, log=print, store=None):
    """Owner changed the paper capital in the config: treat the difference as a
    deposit / withdrawal so open trades and history stay intact."""
    diff = float(market.capital) - float(state.get("capital", market.capital))
    if abs(diff) < 1e-9:
        return
    state["capital"] = market.capital
    state["balance"] += diff
    for k in ("peak_equity", "equity"):
        if state.get(k) is not None:
            state[k] += diff
    for part in (state.get("day") or {}, state.get("week") or {}):
        if part.get("start_equity") is not None:
            part["start_equity"] += diff
    state.setdefault("capital_changes", []).append({"amount": diff, "new_capital": market.capital})
    if store is not None:  # keep the account chart continuous (as if the new capital was there from the start)
        import json
        rows = store.read_lines("equity.jsonl")
        with open(store.path("equity.jsonl"), "w") as f:
            for r in rows:
                for k in ("equity", "balance"):
                    if k in r:
                        r[k] = round(r[k] + diff, 4)
                f.write(json.dumps(r) + "\n")
    log("[%s] paper capital changed by %+.0f to %.0f" % (market.name, diff, market.capital))


def _roll_day(state, local_date, equity):
    if state["day"].get("date") != local_date:
        state["day"] = {
            "date": local_date,
            "start_equity": equity,
            "realized": 0.0,
            "trades": 0,
            "traded_symbols": [],
            "consecutive_losses": 0,
            "halted": None,
            "signals_skipped": {},
        }


def unrealized(market, state, last_px):
    total = 0.0
    for sym, pos in state["positions"].items():
        px = last_px.get(sym, pos.get("last_price", pos["entry"]))
        total += market.pnl(sym, pos["side"], pos["qty"], pos["entry"], px)
    return total


def _close_position(market, store, state, sym, price, fees, reason, when, p, qty=None):
    """Closes the whole position, or only `qty` of it (partial profit booking)."""
    full = state["positions"][sym]
    if qty and qty < full["qty"]:
        share = qty / full["qty"]
        pos = dict(full, qty=qty, entry_fees=full.get("entry_fees", 0.0) * share)
        full["entry_fees"] = full.get("entry_fees", 0.0) - pos["entry_fees"]
        full["qty"] -= qty
    else:
        pos = state["positions"].pop(sym)
    gross = market.pnl(sym, pos["side"], pos["qty"], pos["entry"], price)
    total_fees = pos.get("entry_fees", 0.0) + fees
    net = gross - total_fees
    risk_amt = abs(market.pnl(sym, pos["side"], pos["qty"], pos["entry"], pos["initial_stop"]))
    trade = {
        "id": pos["id"],
        "market": market.name,
        "symbol": sym,
        "side": pos["side"],
        "qty": pos["qty"],
        "entry": round(pos["entry"], 6),
        "exit": round(price, 6),
        "stop": round(pos["initial_stop"], 6),
        "target": round(pos["target"], 6),
        "entry_time": pos["opened_at"],
        "exit_time": when,
        "reason": reason,
        "gross": round(gross, 4),
        "fees": round(total_fees, 4),
        "pnl": round(net, 4),
        "r": round(net / risk_amt, 4) if risk_amt else 0.0,
        "broker": pos.get("broker", "sim"),
        "params_version": pos.get("params_version", 0),
        "features": pos.get("features", {}),
        "mc": pos.get("mc"),
    }
    store.append("trades.jsonl", trade)
    state["balance"] += net
    day = state["day"]
    day["realized"] = day.get("realized", 0.0) + net
    if not (net < 0 and sym in state["positions"]):  # half a trade is not a losing trade yet
        day["consecutive_losses"] = day.get("consecutive_losses", 0) + 1 if net < 0 else 0
    brain.after_close(state, net)
    update_halts(state, p)
    return trade


def tick(market, store, now=None, log=print, bars=None):
    if getattr(market, "options_engine", False):
        from .options import tick as options_tick
        return options_tick(market, store, now, log, bars)
    now = now or dt.datetime.now(UTC)
    p = effective_params(market, store)
    state = store.read_json("state.json") or new_state(market)
    apply_capital_change(state, market, log, store)
    from .lab import gate
    _old_gate = dict(state.get("gate") or {})
    p = gate(market, store, state, p, log)
    sess = market.session(now)
    if sess is None:
        log("[%s] market closed today" % market.name)
        return state
    open_dt, close_dt = sess
    if now < open_dt:
        log("[%s] before open (%s)" % (market.name, open_dt.isoformat()))
        return state

    want = sorted(set(market.symbols) | set(state["positions"]))
    if bars is None:
        bars = market.fetch_all(want, now)
    interval = p["interval_min"]
    step = dt.timedelta(minutes=interval)
    last_px = {}
    split = {}
    for sym, bl in bars.items():
        if sym.startswith("@"):
            continue
        bl = completed(bl, now, interval)
        if not bl:
            continue
        last_px[sym] = bl[-1].c
        day_bars = [b for b in bl if open_dt <= b.t < close_dt]
        history = [b for b in bl if b.t < open_dt and market.regular_hours(b)]
        split[sym] = (day_bars, history)

    spec = market.config.get("context") or {}
    cbars = {k: completed(v, now, interval) for k, v in bars.items() if k.startswith("@")}
    csplit = analysis.ctx_split(cbars, open_dt, close_dt, market.regular_hours)
    equity = state["balance"] + unrealized(market, state, last_px)
    _roll_day(state, open_dt.astimezone(market.tz).date().isoformat(), equity)
    brain.roll_week(state, open_dt.astimezone(market.tz), equity)
    state["peak_equity"] = max(state.get("peak_equity") or equity, equity)
    closed_trades = []

    # ---- exits -----------------------------------------------------------
    for sym in list(state["positions"]):
        pos = state["positions"][sym]
        day_bars, history = split.get(sym, ([], []))
        if pos.get("broker") not in (None, "sim") and market.broker.manages_exits:
            res = market.broker.sync(pos)
            if res:
                closed_trades.append(_close_position(market, store, state, sym, res["price"], res.get("fees", 0.0),
                                                     res["reason"], res.get("time", now.isoformat()), p))
                continue
            held = (now - dt.datetime.fromisoformat(pos["opened_at"])).total_seconds() / 60
            if now >= close_dt - dt.timedelta(minutes=p["flatten_last_min"]) or held >= p["max_hold_minutes"]:
                res = market.broker.close(pos, last_px.get(sym, pos["entry"]))
                reason = "eod" if held < p["max_hold_minutes"] else "time"
                closed_trades.append(_close_position(market, store, state, sym, res["price"], res.get("fees", 0.0),
                                                     reason, now.isoformat(), p))
            continue
        last_checked = dt.datetime.fromisoformat(pos.get("last_bar") or pos["opened_at"])
        allb = history + day_bars
        for idx in range(len(history), len(allb)):
            b = allb[idx]
            if b.t < last_checked:
                continue
            a = atr(allb[max(0, idx - p["atr_n"]):idx + 1], p["atr_n"])
            hit = step_exit(pos, b, p, a, close_dt)
            pos["last_bar"] = (b.t + step).isoformat()
            if hit:
                price, reason = hit
                res = market.broker.close(pos, price)
                closed_trades.append(_close_position(market, store, state, sym, res["price"], res["fees"], reason,
                                                     (b.t + step).isoformat(), p))
                break
            lvl = manage.partial_check(pos, b, p)
            if lvl is not None:
                q = manage.apply_partial(pos, market.lot, market.min_qty)
                if q:
                    res = market.broker.close(dict(pos, qty=q), lvl)
                    closed_trades.append(_close_position(market, store, state, sym, res["price"], res["fees"],
                                                         "partial", (b.t + step).isoformat(), p, qty=q))
                continue
            eq_now = state["balance"]
            used_now = sum(market.notional(s2, q2["qty"], q2["entry"]) for s2, q2 in state["positions"].items()) / p.get("leverage", 1.0)
            o_pnl, o_used = pool.others(market, store)
            add = manage.sweep_add(market, pos, allb[:idx + 1], a, p, eq_now + o_pnl, eq_now + o_pnl - used_now - o_used)
            if add:
                log("[%s] ADD %s %s: %s" % (market.name, sym, add[0], add[3]))
        else:
            # session over and still open (no bars came after the flatten time): flatten at last price
            if now >= close_dt and sym in state["positions"]:
                res = market.broker.close(pos, last_px.get(sym, pos["entry"]))
                closed_trades.append(_close_position(market, store, state, sym, res["price"], res["fees"], "eod",
                                                     now.isoformat(), p))

    # ---- entries ---------------------------------------------------------
    opened = []
    equity = state["balance"] + unrealized(market, state, last_px)
    regimes, regime_info = {}, {}
    for sym in market.symbols:
        if sym in split and split[sym][0]:
            regimes[sym], regime_info[sym] = brain.symbol_regime(split[sym][1] + split[sym][0], p)
    mood, counts = brain.market_mood(regimes)
    recent = store.read_lines("trades.jsonl")[-20:]
    probe = brain.decide(state, p, mood if mood != "unknown" else "range", recent, equity, state.get("peak_equity"), mood)
    state["brain"] = {"mood": mood, "counts": counts, "regimes": regimes, "updated": now.isoformat(),
                      "allow": probe["allow"], "risk_mult": probe["risk_mult"], "notes": probe["notes"]}
    reads_now = analysis.reads_at(csplit, now, market.tz)
    try:
        state["plan"] = dict(analysis.build_plan(market, p, split, reads_now, spec, open_dt, regimes),
                             updated=now.isoformat())
    except Exception as e:  # the plan is for humans; never let it stop trading
        log("[%s] plan error: %r" % (market.name, e))
    try:
        from . import shadow
        shadow.update(market, store, state, {k: v for k, v in split.items() if k in market.symbols}, p, csplit, spec,
                      open_dt, close_dt, now, log)
    except Exception as e:
        log("[%s] shadow error: %r" % (market.name, e))
    vmult, vnote = analysis.vix_mult(reads_now, p)
    cl_block, cl_mult, cl_note = claude_brain.stance(market, store, p, now)
    if now < close_dt:
        for sym in market.symbols:
            if sym not in split:
                continue
            day_bars, history = split[sym]
            if not day_bars:
                continue
            reg = regimes.get(sym, "range")
            rp = brain.regime_params(p, reg)
            if rp is None:
                continue  # choppy: no trade on this symbol now
            spread = market.spread(sym, day_bars[-1].c)
            # Only fresh signals: a trigger bar that closed at most `signal_max_age_bars`
            # bars ago (so a 15-minute wake-up still catches it). The fill is at the
            # LATEST close, not the old trigger price, with stop/target shifted along.
            sig = None
            max_age = p.get("signal_max_age_bars", 2) * step
            for j in range(len(day_bars)):
                if now - (day_bars[j].t + step) > max_age:
                    continue
                ctx = analysis.ctx_for(spec, sym, analysis.reads_at(csplit, day_bars[j].t, market.tz))
                s = find_signal(sym, day_bars[:j + 1], history, rp, open_dt, close_dt, market.tz, spread, ctx)
                if s and (s["bar_time"] + "|" + sym) not in state["day"].get("seen_signals", []):
                    sig = s
                    break
            if not sig:
                continue
            state["day"].setdefault("seen_signals", []).append(sig["bar_time"] + "|" + sym)
            latest = day_bars[-1].c
            if (sig["side"] == "long" and not sig["stop"] < latest < sig["target"]) or \
                    (sig["side"] == "short" and not sig["target"] < latest < sig["stop"]):
                continue  # price already ran past the stop or the target
            shift0 = latest - sig["entry"]
            sig.update(entry=latest, stop=sig["stop"] + shift0, target=sig["target"] + shift0,
                       bar_time=(day_bars[-1].t + step).isoformat())
            ok, why = allow_entry(state, sym, p)
            dec = brain.decide(state, p, reg, recent, equity, state.get("peak_equity"), mood)
            if ok and not dec["allow"]:
                ok, why = False, dec["notes"][0]
            if ok and cl_block:
                ok, why = False, cl_block
            if not ok:
                sk = state["day"].setdefault("signals_skipped", {})
                sk[why] = sk.get(why, 0) + 1
                note_decision(state, sym, sig, "skipped", why)
                continue
            steps_left = int((close_dt - now).total_seconds() // 60 // interval)
            steps = min(steps_left, int(p["max_hold_minutes"] // interval))
            mc = p_target_first(history + day_bars, sig["side"], sig["entry"], sig["stop"], sig["target"], steps)
            if p["min_mc_prob"] > 0 and mc and mc["p_target"] < p["min_mc_prob"]:
                sk = state["day"].setdefault("signals_skipped", {})
                sk["time machine odds"] = sk.get("time machine odds", 0) + 1
                continue
            used = sum(market.notional(s, q["qty"], q["entry"]) for s, q in state["positions"].items()) / p.get("leverage", 1.0)
            o_pnl, o_used = pool.others(market, store)  # shared capital pool (stocks + F&O)
            cash = state["balance"] + o_pnl - used - o_used
            sp = dict(rp)
            if vnote:
                dec["risk_mult"] = round(dec["risk_mult"] * vmult, 3)
                dec["notes"] = dec["notes"] + [vnote]
            if cl_mult < 1:
                dec["risk_mult"] = round(dec["risk_mult"] * cl_mult, 3)
                dec["notes"] = dec["notes"] + [cl_note]
            sp["risk_per_trade_pct"] = p["risk_per_trade_pct"] * dec["risk_mult"]
            qty = position_size(equity + o_pnl, cash, sig["entry"], sig["stop"], sp, market.lot, market.min_qty)
            if qty <= 0:
                continue
            chk = claude_brain.final_check(market, store, state, p, sig, day_bars, history, reads_now, reg, now, None, log)
            if chk:
                why = None if chk["take"] else chk["why"]
                if not why:
                    dec["risk_mult"] = round(dec["risk_mult"] * chk["risk_mult"], 3)
                    dec["notes"] = dec["notes"] + [chk["why"]]
                    sp["risk_per_trade_pct"] = p["risk_per_trade_pct"] * dec["risk_mult"]
                    qty = position_size(equity + o_pnl, cash, sig["entry"], sig["stop"], sp, market.lot, market.min_qty)
                    why = None if qty > 0 else "Claude's stop does not fit the risk limit"
                if why:
                    sk = state["day"].setdefault("signals_skipped", {})
                    sk["Claude check"] = sk.get("Claude check", 0) + 1
                    note_decision(state, sym, sig, "skipped", why)
                    continue
            fill = market.broker.open(sym, sig["side"], qty, sig["entry"], sig["stop"], sig["target"])
            if not fill:
                continue
            shift = fill["price"] - sig["entry"]
            pos = {
                "id": uuid.uuid4().hex[:12],
                "symbol": sym,
                "side": sig["side"],
                "qty": qty,
                "entry": fill["price"],
                "entry_fees": fill.get("fees", 0.0),
                "stop": sig["stop"] + shift,
                "initial_stop": sig["stop"] + shift,
                "target": sig["target"] + shift,
                "opened_at": sig["bar_time"],
                "last_bar": sig["bar_time"],
                "features": dict(sig["features"], regime=reg, mood=mood, risk_mult=dec["risk_mult"],
                                 **{k: v for k, v in regime_info.get(sym, {}).items()}),
                "trail_atr": max(rp.get("trail_atr", 0.0), p.get("base_trail_atr", 0.0)),
                "trail_start_r": rp.get("trail_start_r", 1.0),
                "brain_notes": dec["notes"],
                "mc": mc,
                "broker": market.broker.name,
                "broker_order_id": fill.get("id"),
                "params_version": p["_version"],
            }
            state["positions"][sym] = pos
            state["day"]["trades"] += 1
            state["day"]["traded_symbols"].append(sym)
            opened.append(pos)
            note_decision(state, sym, sig, "TRADE", "%s, risk %.2f%%" % (p.get("lab_active") or p["setup"], sp["risk_per_trade_pct"]))

    for sym, pos in state["positions"].items():
        if sym in last_px:
            pos["last_price"] = last_px[sym]
    equity = state["balance"] + unrealized(market, state, last_px)
    state["equity"] = round(equity, 4)
    state["last_tick"] = now.isoformat()
    store.append("equity.jsonl", {"t": now.isoformat(), "equity": round(equity, 4),
                                  "balance": round(state["balance"], 4), "open": len(state["positions"])})
    from .monitor import observe
    observe(market, store, state, p, now, split, (open_dt, close_dt), closed_trades, opened, _old_gate, log, csplit)
    store.write_json("state.json", state)
    store.write_json("summary.json", build_summary(market, store, state, p))
    for t in closed_trades:
        log("[%s] EXIT %s %s %s @ %.4f (%s) pnl=%.2f %s" % (market.name, t["symbol"], t["side"], t["qty"], t["exit"],
                                                          t["reason"], t["pnl"], market.currency))
    for o in opened:
        log("[%s] ENTRY %s %s %s @ %.4f stop %.4f target %.4f" % (market.name, o["symbol"], o["side"], o["qty"],
                                                                 o["entry"], o["stop"], o["target"]))
    log("[%s] tick %s equity %.2f %s, open %d" % (market.name, now.isoformat(timespec="minutes"), equity,
                                                  market.currency, len(state["positions"])))
    return state
