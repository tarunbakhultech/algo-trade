"""Index options (NIFTY / BANKNIFTY / SENSEX) on PAPER.

The signal is read on the INDEX chart with the same smart analysis as stocks
(index trend, EMA, Supertrend, MACD, CPR, previous-day levels, VIX). The trade
is an option BUY: bullish -> ATM call (CE), bearish -> ATM put (PE). Buying
options means the most you can lose is the premium paid, but time decay
(theta) eats the premium every minute, which is why every trade has a time
limit and nothing is held overnight.

Prices:
  * live: real option LTP from Upstox (option contract list + market quote),
    with the implied volatility solved from it; the model below fills the gaps
    between checks.
  * backtest: Black-Scholes with India VIX as implied volatility (x a factor
    per index) and the real time left to expiry. Upstox does not serve
    expired option candles for free, so the backtest is a MODEL, said so on
    the dashboard.

Sizing keeps the 0.5% risk rule: lots = risk budget / (expected loss per lot
if the index hits the stop + costs). If even one lot risks more, no trade.
"""

from __future__ import annotations

import calendar
import datetime as dt
import math
import uuid

from . import analysis, brain
from .bars import completed, UTC
from .exits import step_exit
from .indicators import atr
from .risk import allow_entry, update_halts
from .strategy import find_signal, merged

R_FREE = 0.065
YEAR = 365.0 * 86400


# --- pricing -----------------------------------------------------------------
def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(spot, strike, t_years, iv, kind):
    """Black-Scholes price of a European option (kind 'CE' or 'PE')."""
    t = max(t_years, 1e-6)
    iv = max(iv, 0.01)
    d1 = (math.log(spot / strike) + (R_FREE + iv * iv / 2) * t) / (iv * math.sqrt(t))
    d2 = d1 - iv * math.sqrt(t)
    if kind == "CE":
        return spot * _ncdf(d1) - strike * math.exp(-R_FREE * t) * _ncdf(d2)
    return strike * math.exp(-R_FREE * t) * _ncdf(-d2) - spot * _ncdf(-d1)


def delta(spot, strike, t_years, iv, kind):
    t = max(t_years, 1e-6)
    d1 = (math.log(spot / strike) + (R_FREE + iv * iv / 2) * t) / (max(iv, 0.01) * math.sqrt(t))
    return _ncdf(d1) if kind == "CE" else _ncdf(d1) - 1


def implied_vol(price, spot, strike, t_years, kind):
    lo, hi = 0.01, 3.0
    if price <= bs(spot, strike, t_years, lo, kind):
        return lo
    for _ in range(60):
        mid = (lo + hi) / 2
        if bs(spot, strike, t_years, mid, kind) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


# --- expiries ----------------------------------------------------------------
def _trading_day_back(d, holidays):
    while d.weekday() >= 5 or d.isoformat() in holidays:
        d -= dt.timedelta(days=1)
    return d


def expiry_for(today, rule, holidays=()):
    """Nearest expiry strictly AFTER today (no same-day expiry trading: gamma
    and theta are brutal on expiry day). rule: {"expiry": weekly|monthly, "weekday": 0-6}."""
    wd = rule.get("weekday", 1)
    if rule.get("expiry") == "monthly":
        y, m = today.year, today.month
        for _ in range(3):
            last = dt.date(y, m, calendar.monthrange(y, m)[1])
            while last.weekday() != wd:
                last -= dt.timedelta(days=1)
            e = _trading_day_back(last, holidays)
            if e > today:
                return e
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    d = today + dt.timedelta(days=1)
    for _ in range(21):
        if d.weekday() == wd:
            e = _trading_day_back(d, holidays)
            if e > today:
                return e
        d += dt.timedelta(days=1)
    return today + dt.timedelta(days=7)


def years_left(now, expiry, tz):
    end = dt.datetime.combine(expiry, dt.time(15, 30), tzinfo=tz)
    return max((end - now).total_seconds(), 300) / YEAR


def iv_at(reads, rule):
    v = (reads or {}).get("VIX")
    base = (v["price"] if v else 14.0) / 100.0
    return base * rule.get("iv_x", 1.0)


# --- the trade plan ----------------------------------------------------------
def plan_trade(market, sym, sig, now, iv, equity, cash, p, risk_mult, quote=None):
    """Turns an index signal into an option order. Returns dict or (None, why)."""
    rule = market.underlyings[sym]
    view = "bullish" if sig["side"] == "long" else "bearish"
    kind = "CE" if view == "bullish" else "PE"
    spot = sig["entry"]
    expiry = rule.get("_live_expiry") or expiry_for(now.astimezone(market.tz).date(), rule, market.holidays)
    t = years_left(now, expiry, market.tz)
    lot = int(rule.get("_live_lot") or rule["lot"])
    step = rule["step"]
    atm = round(spot / step) * step
    budget = equity * p["risk_per_trade_pct"] * risk_mult / 100.0
    d_spot = abs(sig["entry"] - sig["stop"])
    hold_min = p.get("max_hold_minutes", 120)
    tried = []
    # ATM first; if one lot risks too much, try up to 2 strikes out of the money (cheaper)
    for k in range(0, 3):
        strike = atm + (k * step if kind == "CE" else -k * step)
        q = quote(sym, kind, strike, expiry) if quote else None
        prem = q["ltp"] if q and q.get("ltp") else bs(spot, strike, t, iv, kind)
        if q and q.get("ltp"):
            iv_use = implied_vol(prem, spot, strike, t, kind)
        else:
            iv_use = iv
        if prem < 5:
            tried.append("%s%d premium too small" % (kind, strike))
            continue
        spot_stop = sig["stop"]
        t_stop = years_left(now + dt.timedelta(minutes=hold_min / 2), expiry, market.tz)
        prem_at_stop = bs(spot_stop, strike, t_stop, iv_use, kind)
        floor = prem * (1 - p.get("prem_stop_pct", 35) / 100.0)
        stop_prem = max(prem_at_stop, floor)
        cost_lot = market.fees("buy", lot, prem) + market.fees("sell", lot, stop_prem) + \
            lot * prem * market.slippage_bps / 1e4 * 2
        loss_lot = (prem - stop_prem) * lot + cost_lot
        lots = int(budget // loss_lot) if loss_lot > 0 else 0
        # owner's choice (small account): allow ONE lot even when it risks more than
        # the per-trade budget, but never above max_trade_risk_pct, and not while the
        # brain has cut risk hard (drawdown / losing streak)
        if lots < 1 and p.get("min_one_lot") and risk_mult >= 0.5 and \
                loss_lot <= equity * p.get("max_trade_risk_pct", 0) / 100.0:
            lots = 1
        lots = min(lots, int(p.get("max_lots", 10)))
        cap = min(cash, equity * p["max_position_pct"] / 100.0)
        lots = min(lots, int(cap * 0.98 // (prem * lot)))
        if lots < 1:
            tried.append("%s%d: 1 lot needs %.0f premium / risks %.0f (budget %.0f)" % (
                kind, strike, prem * lot, loss_lot, budget))
            continue
        t_tgt = years_left(now + dt.timedelta(minutes=hold_min / 3), expiry, market.tz)
        return {
            "kind": kind, "strike": strike, "expiry": expiry.isoformat(), "lot": lot, "lots": lots,
            "qty": lots * lot, "premium": prem, "iv": iv_use, "stop_prem": stop_prem, "floor": floor,
            "target_prem": bs(sig["target"], strike, t_tgt, iv_use, kind), "view": view,
            "key": (q or {}).get("key"), "equity": equity, "real_quote": bool(q and q.get("ltp")), "est_loss": loss_lot * lots,
            "delta": round(delta(spot, strike, t, iv_use, kind), 3),
            "risk_pct": round(loss_lot * lots / equity * 100, 2),
        }, None
    return None, "; ".join(tried) or "no strike fits"


def prem_now(pos, spot, when, tz):
    o = pos["option"]
    return bs(spot, o["strike"], years_left(when, dt.date.fromisoformat(o["expiry"]), tz), pos["iv"], o["kind"])


def check_bar(pos, bar, p, a, close_dt, tz, step):
    """Exit check on one completed index bar. Returns (premium, reason) or None."""
    sp = pos["spot"]
    hit = step_exit(sp, bar, p, a, close_dt)
    end = bar.t + step
    if hit:
        spot_px, reason = hit
        return max(0.05, prem_now(pos, spot_px, end, tz)), reason
    # premium floor (a fast IV drop / theta can hurt before the index stop)
    worst_spot = bar.l if pos["option"]["kind"] == "CE" else bar.h
    worst = prem_now(pos, worst_spot, end, tz)
    if worst <= pos["floor"]:
        return pos["floor"], "stop"
    lvl = partial_level(pos, p)
    if lvl is not None:
        best = bar.h if sp["side"] == "long" else bar.l
        if (sp["side"] == "long" and best >= lvl) or (sp["side"] == "short" and best <= lvl):
            return max(0.05, prem_now(pos, lvl, end, tz)), "partial"
    return None


def partial_level(pos, p):
    """Index level where half the lots are booked (+partial_r x risk), or None."""
    sp = pos["spot"]
    if pos.get("partial_done") or not p.get("partial_r"):
        return None
    r = abs(sp["entry"] - sp["initial_stop"])
    return sp["entry"] + p["partial_r"] * r if sp["side"] == "long" else sp["entry"] - p["partial_r"] * r


def after_partial(pos):
    """Half the lots booked (with 1 lot: nothing sold) and the stop moved to entry,
    so the rest can no longer turn into a loss on the index stop. Returns qty sold."""
    sold = pos["option"]["lots"] // 2
    pos["option"]["lots"] -= sold
    pos["partial_done"] = True
    sp = pos["spot"]
    sp["stop"] = max(sp["stop"], sp["entry"]) if sp["side"] == "long" else min(sp["stop"], sp["entry"])
    pos["floor"] = max(pos["floor"], pos["entry"] * 0.9)
    return sold * pos["option"]["lot"]


# --- live tick ---------------------------------------------------------------
def tick(market, store, now=None, log=print, bars=None):
    from .engine import _close_position, _roll_day, apply_capital_change, effective_params, new_state
    from .summary import build_summary
    now = now or dt.datetime.now(UTC)
    p = effective_params(market, store)
    state = store.read_json("state.json") or new_state(market)
    apply_capital_change(state, market, log, store)
    sess = market.session(now)
    if sess is None:
        log("[%s] market closed today" % market.name)
        return state
    open_dt, close_dt = sess
    if now < open_dt:
        log("[%s] before open" % market.name)
        return state
    interval = p["interval_min"]
    step = dt.timedelta(minutes=interval)
    if bars is None:
        bars = market.fetch_all(market.symbols, now)
    split, last_spot = {}, {}
    for sym in market.symbols:
        bl = completed(bars.get(sym, []), now, interval)
        if bl:
            last_spot[sym] = bl[-1].c
            split[sym] = ([b for b in bl if open_dt <= b.t < close_dt], [b for b in bl if b.t < open_dt])
    cbars = {k: completed(v, now, interval) for k, v in bars.items() if k.startswith("@")}
    csplit = analysis.ctx_split(cbars, open_dt, close_dt)
    reads = analysis.reads_at(csplit, now, market.tz)
    live_spot = market.index_ltp() if hasattr(market, "index_ltp") else {}
    last_spot.update({k: v for k, v in live_spot.items() if v})

    def mark(pos):
        q = market.option_ltp(pos) if hasattr(market, "option_ltp") else None
        if q:
            o = pos["option"]
            t = years_left(now, dt.date.fromisoformat(o["expiry"]), market.tz)
            pos["iv"] = implied_vol(q, last_spot.get(pos["symbol"], pos["spot"]["entry"]), o["strike"], t, o["kind"])
            return q, True
        return prem_now(pos, last_spot.get(pos["symbol"], pos["spot"]["entry"]), now, market.tz), False

    equity = state["balance"] + sum((pp.get("last_price", pp["entry"]) - pp["entry"]) * pp["qty"]
                                    for pp in state["positions"].values())
    _roll_day(state, open_dt.astimezone(market.tz).date().isoformat(), equity)
    brain.roll_week(state, open_dt.astimezone(market.tz), equity)
    state["peak_equity"] = max(state.get("peak_equity") or equity, equity)
    closed, opened = [], []

    # exits: walk completed index bars since the last check, then the live price
    for sym in list(state["positions"]):
        pos = state["positions"][sym]
        day, hist = split.get(sym, ([], []))
        allb = hist + day
        last_checked = dt.datetime.fromisoformat(pos.get("last_bar") or pos["opened_at"])
        hit = None
        for i in range(len(hist), len(allb)):
            b = allb[i]
            if b.t < last_checked:
                continue
            pos["last_bar"] = (b.t + step).isoformat()
            hit = check_bar(pos, b, p, atr(allb[max(0, i - p["atr_n"]):i + 1], p["atr_n"]), close_dt, market.tz, step)
            if hit and hit[1] == "partial":
                fill = market.fill_price(sym, "sell", hit[0])
                q = after_partial(pos)
                if q:
                    closed.append(_close_position(market, store, state, sym, fill, market.fees("sell", q, fill),
                                                  "partial", (b.t + step).isoformat(), p, qty=q))
                hit = None
                continue
            if hit:
                hit = hit + ((b.t + step).isoformat(),)
                break
        if not hit:
            px, real = mark(pos)
            s = last_spot.get(sym)
            sp = pos["spot"]
            up = sp["side"] == "long"
            lvl = partial_level(pos, p)
            if s is not None and lvl is not None and ((up and s >= lvl) or (not up and s <= lvl)):
                fill = market.fill_price(sym, "sell", px)
                q = after_partial(pos)
                if q:
                    closed.append(_close_position(market, store, state, sym, fill, market.fees("sell", q, fill),
                                                  "partial", now.isoformat(), p, qty=q))
            if s is not None and ((up and s <= sp["stop"]) or (not up and s >= sp["stop"])):
                hit = (px, "stop", now.isoformat())
            elif s is not None and ((up and s >= sp["target"]) or (not up and s <= sp["target"])):
                hit = (px, "target", now.isoformat())
            elif px <= pos["floor"]:
                hit = (px, "stop", now.isoformat())
            elif now >= close_dt - dt.timedelta(minutes=p["flatten_last_min"]):
                hit = (px, "eod", now.isoformat())
            pos["last_price"] = px
            pos["price_source"] = "upstox" if real else "model"
        if hit:
            px, reason, when = hit
            fill = market.fill_price(sym, "sell", px)
            closed.append(_close_position(market, store, state, sym, fill, market.fees("sell", pos["qty"], fill),
                                          reason, when, p))

    # entries
    equity = state["balance"] + sum((pp.get("last_price", pp["entry"]) - pp["entry"]) * pp["qty"]
                                    for pp in state["positions"].values())
    regimes, info = {}, {}
    for sym, (day, hist) in split.items():
        if day:
            regimes[sym], info[sym] = brain.symbol_regime(hist + day, p)
    mood, counts = brain.market_mood(regimes)
    recent = store.read_lines("trades.jsonl")[-20:]
    probe = brain.decide(state, p, mood if mood != "unknown" else "range", recent, equity, state.get("peak_equity"), mood)
    state["brain"] = {"mood": mood, "counts": counts, "regimes": regimes, "updated": now.isoformat(),
                      "allow": probe["allow"], "risk_mult": probe["risk_mult"], "notes": probe["notes"]}
    spec = market.config.get("context") or {}
    try:
        plan = analysis.build_plan(market, p, split, reads, spec, open_dt, regimes)
        for c in plan["candidates"]:
            rule = market.underlyings.get(c["symbol"], {})
            kind = "CE" if c["side"] == "long" else "PE"
            c["watch"] = c["watch"].replace("buy on", "buy %s %s CE on" % (c["symbol"], int(round(c["price"] / rule.get("step", 50)) * rule.get("step", 50)))) \
                if kind == "CE" else c["watch"].replace("short on", "buy %s %s PE on" % (c["symbol"], int(round(c["price"] / rule.get("step", 50)) * rule.get("step", 50))))
        state["plan"] = dict(plan, updated=now.isoformat(), iv_pct=round(iv_at(reads, {}) * 100, 2))
    except Exception as e:
        log("[%s] plan error: %r" % (market.name, e))
    vmult, vnote = analysis.vix_mult(reads, p)
    if now < close_dt:
        for sym, (day, hist) in split.items():
            if not day:
                continue
            reg = regimes.get(sym, "range")
            rp = brain.regime_params(p, reg)
            if rp is None:
                continue
            sig = None
            for j in range(len(day)):
                if now - (day[j].t + step) > p.get("signal_max_age_bars", 2) * step:
                    continue
                ctx = analysis.ctx_for(spec, sym, analysis.reads_at(csplit, day[j].t, market.tz))
                s = find_signal(sym, day[:j + 1], hist, rp, open_dt, close_dt, market.tz, 0.0, ctx)
                if s and (s["bar_time"] + "|" + sym) not in state["day"].get("seen_signals", []):
                    sig = s
                    break
            if not sig:
                continue
            state["day"].setdefault("seen_signals", []).append(sig["bar_time"] + "|" + sym)
            latest = last_spot.get(sym, day[-1].c)
            if (sig["side"] == "long" and not sig["stop"] < latest < sig["target"]) or \
                    (sig["side"] == "short" and not sig["target"] < latest < sig["stop"]):
                continue
            sh = latest - sig["entry"]
            sig.update(entry=latest, stop=sig["stop"] + sh, target=sig["target"] + sh)
            ok, why = allow_entry(state, sym, p)
            dec = brain.decide(state, p, reg, recent, equity, state.get("peak_equity"), mood)
            if ok and not dec["allow"]:
                ok, why = False, dec["notes"][0]
            sk = state["day"].setdefault("signals_skipped", {})
            if not ok:
                sk[why] = sk.get(why, 0) + 1
                continue
            used = sum(pp["entry"] * pp["qty"] for pp in state["positions"].values())
            order, why = plan_trade(market, sym, sig, now, iv_at(reads, market.underlyings[sym]), equity,
                                    state["balance"] - used, p, dec["risk_mult"] * vmult,
                                    getattr(market, "option_quote", None))
            if not order:
                sk["1 lot too risky"] = sk.get("1 lot too risky", 0) + 1
                log("[%s] skip %s: %s" % (market.name, sym, why))
                continue
            pos = _new_position(market, sym, sig, order, reg, mood, dec, p, now.isoformat(), info.get(sym, {}), vnote)
            state["positions"][sym] = pos
            state["day"]["trades"] += 1
            state["day"]["traded_symbols"].append(sym)
            opened.append(pos)

    equity = state["balance"] + sum((pp.get("last_price", pp["entry"]) - pp["entry"]) * pp["qty"]
                                    for pp in state["positions"].values())
    state["equity"] = round(equity, 4)
    state["last_tick"] = now.isoformat()
    store.append("equity.jsonl", {"t": now.isoformat(), "equity": round(equity, 4),
                                  "balance": round(state["balance"], 4), "open": len(state["positions"])})
    store.write_json("state.json", state)
    store.write_json("summary.json", build_summary(market, store, state, p))
    for t in closed:
        log("[%s] EXIT %s @ %.2f (%s) pnl=%.2f" % (market.name, t["features"].get("option", t["symbol"]), t["exit"],
                                                      t["reason"], t["pnl"]))
    for o in opened:
        log("[%s] BUY %s x%d lots @ %.2f (%s, index %.2f, stop idx %.2f, target idx %.2f)" % (
            market.name, o["option_name"], o["option"]["lots"], o["entry"], o["price_source"],
            o["spot"]["entry"], o["spot"]["stop"], o["spot"]["target"]))
    log("[%s] tick %s equity %.2f INR, open %d" % (market.name, now.isoformat(timespec="minutes"), equity,
                                                   len(state["positions"])))
    return state


def _new_position(market, sym, sig, o, reg, mood, dec, p, when, info, vnote=None):
    fill = market.fill_price(sym, "buy", o["premium"])
    name = "%s %s %d %s" % (sym, dt.date.fromisoformat(o["expiry"]).strftime("%d%b").upper(), o["strike"], o["kind"])
    rp = brain.regime_params(p, reg) or p
    return {
        "id": uuid.uuid4().hex[:12], "symbol": sym, "side": "long", "qty": o["qty"],
        "entry": fill, "entry_fees": market.fees("buy", o["qty"], fill),
        "stop": o["stop_prem"], "initial_stop": o["stop_prem"], "target": o["target_prem"], "floor": o["floor"],
        "iv": o["iv"], "option": {k: o[k] for k in ("kind", "strike", "expiry", "lot", "lots", "key", "view", "delta")},
        "option_name": name, "price_source": "upstox" if o["real_quote"] else "model",
        "spot": {"side": sig["side"], "entry": sig["entry"], "stop": sig["stop"], "initial_stop": sig["stop"],
                 "target": sig["target"], "opened_at": sig["bar_time"],
                 "trail_atr": max(rp.get("trail_atr", 0.0), p.get("opt_trail_atr", 0.0)),
                 "trail_start_r": min(rp.get("trail_start_r", 1.0), p.get("opt_trail_start_r", 1.0))},
        "opened_at": sig["bar_time"], "last_bar": sig["bar_time"], "last_price": fill,
        "features": dict(sig["features"], regime=reg, mood=mood, risk_mult=dec["risk_mult"], option=name,
                         view=o["view"], iv=round(o["iv"] * 100, 2), risk_pct=o["risk_pct"],
                         capital_used_pct=round(o["premium"] * o["qty"] / max(1.0, o.get("equity", 1.0)) * 100, 1), **info),
        "brain_notes": dec["notes"] + ([vnote] if vnote else []), "mc": None, "broker": "sim",
        "params_version": p.get("_version", 0),
    }


# --- backtest ----------------------------------------------------------------
def backtest(market, bars_by_sym, params, days=None, capital=None):
    p = merged(params)
    step = dt.timedelta(minutes=p["interval_min"])
    balance = capital or market.capital
    trades = []
    carry = {"week": {}, "peak": balance}
    spec = market.config.get("context") or {}
    ctx_bars = {k: v for k, v in bars_by_sym.items() if k.startswith("@")}
    und = {k: v for k, v in bars_by_sym.items() if not k.startswith("@")}
    all_days = sorted({b.t.astimezone(market.tz).date() for bl in und.values() for b in bl})
    for day in all_days:
        if days and day not in set(days):
            continue
        sess = market.session_for_day(day)
        if not sess:
            continue
        open_dt, close_dt = sess
        per, times = {}, set()
        for sym, bl in und.items():
            h = [b for b in bl if b.t < open_dt][-800:]
            td = [b for b in bl if open_dt <= b.t < close_dt]
            if td:
                per[sym] = (h, td)
                times.update(b.t for b in td)
        csplit = analysis.ctx_split(ctx_bars, open_dt, close_dt)
        state = {"positions": {}, "day": {"date": str(day), "start_equity": balance, "realized": 0.0, "trades": 0,
                                          "traded_symbols": [], "consecutive_losses": 0, "halted": None},
                 "week": carry["week"]}
        brain.roll_week(state, open_dt.astimezone(market.tz), balance)
        for t in sorted(times):
            reads = analysis.reads_at(csplit, t, market.tz)
            for sym in list(state["positions"]):
                h, td = per[sym]
                i = next((k for k, b in enumerate(td) if b.t == t), None)
                pos = state["positions"][sym]
                if i is None or t < dt.datetime.fromisoformat(pos["opened_at"]):
                    continue
                allb = h + td[:i + 1]
                hit = check_bar(pos, td[i], p, atr(allb[-(p["atr_n"] + 1):], p["atr_n"]), close_dt, market.tz, step)
                part_q = None
                if hit and hit[1] == "partial":
                    part_q = after_partial(pos)
                    if not part_q:
                        hit = None  # 1 lot: only the stop moved to entry
                if hit:
                    q = part_q or pos["qty"]
                    px = market.fill_price(sym, "sell", hit[0])
                    ef = pos["entry_fees"] * q / pos["qty"]
                    fees = ef + market.fees("sell", q, px)
                    net = (px - pos["entry"]) * q - fees
                    risk = (pos["entry"] - pos["initial_stop"]) * q
                    trades.append({"symbol": sym, "side": pos["spot"]["side"], "entry_time": pos["opened_at"],
                                   "exit_time": (t + step).isoformat(), "reason": hit[1], "pnl": net,
                                   "r": net / risk if risk > 0 else 0.0, "features": pos["features"],
                                   "option": pos["option_name"], "entry": pos["entry"], "exit": px, "qty": q})
                    if part_q:
                        pos["qty"] -= q
                        pos["entry_fees"] -= ef
                    else:
                        del state["positions"][sym]
                    balance += net
                    state["day"]["realized"] += net
                    state["day"]["consecutive_losses"] = state["day"]["consecutive_losses"] + 1 if net < 0 else 0
                    brain.after_close(state, net)
                    update_halts(state, p)
            for sym, (h, td) in per.items():
                i = next((k for k, b in enumerate(td) if b.t == t), None)
                if i is None:
                    continue
                ok, _ = allow_entry(state, sym, p)
                if not ok:
                    continue
                reg, inf = brain.symbol_regime(h + td[:i + 1], p)
                rp = brain.regime_params(p, reg)
                if rp is None:
                    continue
                sig = find_signal(sym, td[:i + 1], h, rp, open_dt, close_dt, market.tz, 0.0,
                                  analysis.ctx_for(spec, sym, reads))
                if not sig:
                    continue
                dec = brain.decide(state, p, reg, trades[-20:], balance, carry["peak"])
                if not dec["allow"]:
                    continue
                vm, _ = analysis.vix_mult(reads, p)
                used = sum(q["entry"] * q["qty"] for q in state["positions"].values())
                when = t + step
                order, _ = plan_trade(market, sym, sig, when, iv_at(reads, market.underlyings[sym]), balance,
                                      balance - used, p, dec["risk_mult"] * vm)
                if not order:
                    continue
                state["positions"][sym] = _new_position(market, sym, sig, order, reg, None, dec, p,
                                                        when.isoformat(), inf)
                state["day"]["trades"] += 1
                state["day"]["traded_symbols"].append(sym)
        carry["week"] = state["week"]
        carry["peak"] = max(carry["peak"], balance)
    return trades
