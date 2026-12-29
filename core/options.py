"""Index options (NIFTY / BANKNIFTY / SENSEX) on PAPER.

The signal is read on the INDEX chart with the same smart analysis as stocks
(index trend, EMA, Supertrend, MACD, CPR, previous-day levels, VIX). The trade
is an option BUY: bullish -> ATM call (CE), bearish -> ATM put (PE). Buying
options means the most you can lose is the premium paid, but time decay
(theta) eats the premium every minute, which is why every trade has a time
limit and is sold the same day unless core/carry.py keeps it for one night.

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

from . import analysis, brain, carry, claude_brain, pool
from .bars import completed, UTC
from .exits import step_exit
from .indicators import atr
from .risk import allow_entry, note_decision, update_halts
from .strategy import find_signal, merged

R_FREE = 0.065
YEAR = 365.0 * 86400
HISTORY_DAYS = 12  # the chart facts look back 10 sessions, like the study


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


def close_time(tz):
    """Exchange close (options expire then)."""
    return dt.time(15, 30)


def years_left(now, expiry, tz):
    end = dt.datetime.combine(expiry, close_time(tz), tzinfo=tz)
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
    hold_min = min(p.get("max_hold_minutes", 120), 120)  # sizing assumes the stop is hit within an hour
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
        if prem < p.get("min_premium", 5):
            tried.append("%s%d premium too small" % (kind, strike))
            continue
        hedge = hedge_leg(market, sym, kind, strike, sig, spot, t, iv_use, expiry, step, p, quote, now)
        shape = {"option": {"strike": strike, "kind": kind, "expiry": expiry.isoformat(),
                            "hedge_strike": hedge and hedge["strike"]}, "iv": iv_use}
        net_mid = prem - (hedge["premium"] if hedge else 0.0)
        e_net, e_fees = entry_cost(market, lot, prem, hedge and hedge["premium"])
        spot_stop = sig["stop"]
        stop_at = now + dt.timedelta(minutes=hold_min / 2)
        prem_at_stop = prem_now(shape, spot_stop, stop_at, market.tz)
        floor = e_net * (1 - p.get("prem_stop_pct", 35) / 100.0)
        stop_prem = max(prem_at_stop, floor)
        x_net, x_fees = exit_cost(market, shape, lot, stop_prem, spot_stop, stop_at)
        loss_lot = (e_net - x_net) * lot + e_fees + x_fees
        prem = net_mid
        if p.get("deploy_pct"):
            dep = deploy_size(market, shape, sig, spot, now, lot, e_net, equity, cash, p, risk_mult,
                              prem + (hedge["premium"] if hedge else 0.0), hedge and hedge["premium"])
            if not dep:
                tried.append("%s%d: no lot count keeps the stop outside normal noise" % (kind, strike))
                continue
            dep.update({"kind": kind, "strike": strike, "expiry": expiry.isoformat(), "lot": lot, "premium": net_mid,
                        "iv": iv_use, "view": view, "long_premium": prem + (hedge["premium"] if hedge else 0.0),
                        "hedge_strike": hedge and hedge["strike"], "hedge_premium": hedge and hedge["premium"],
                        "hedge_key": hedge and hedge.get("key"), "hedge_why": hedge and hedge["why"],
                        "key": (q or {}).get("key"), "equity": equity, "real_quote": bool(q and q.get("ltp")),
                        "delta": round(delta(spot, strike, t, iv_use, kind), 3)})
            return dep, None
        lots = int(budget // loss_lot) if loss_lot > 0 else 0
        # owner's choice (small account): allow ONE lot even when it risks more than
        # the per-trade budget, but never above max_trade_risk_pct, and not while the
        # brain has cut risk hard (drawdown / losing streak)
        if lots < 1 and p.get("min_one_lot") and risk_mult >= p.get("one_lot_min_mult", 0.5) and \
                loss_lot <= equity * p.get("max_trade_risk_pct", 0) / 100.0:
            lots = 1
        lots = min(lots, int(p.get("max_lots", 10)))
        cap = min(cash, equity * p["max_position_pct"] / 100.0)
        lots = min(lots, int(cap * 0.98 // (prem * lot)))
        if lots < 1:
            tried.append("%s%d: 1 lot needs %.0f premium / risks %.0f (budget %.0f)" % (
                kind, strike, prem * lot, loss_lot, budget))
            continue
        if p.get("max_cost_r"):
            cr = _cost_share(market, shape, lots * lot, prem, hedge, stop_prem, spot_stop, stop_at, e_net, x_net)
            if cr > p["max_cost_r"] and hedge:  # 4 orders on a tiny position: the hedge costs more than it saves
                return plan_trade(market, sym, sig, now, iv, equity, cash, dict(p, hedge_mode="off"), risk_mult, quote)
            if cr > p["max_cost_r"]:
                tried.append("%s%d: charges + slippage are %.0f%% of the risk" % (kind, strike, cr * 100))
                continue
        return {
            "kind": kind, "strike": strike, "expiry": expiry.isoformat(), "lot": lot, "lots": lots,
            "qty": lots * lot, "premium": prem, "iv": iv_use, "stop_prem": stop_prem, "floor": floor,
            "target_prem": prem_now(shape, sig["target"], now + dt.timedelta(minutes=hold_min / 3), market.tz),
            "view": view, "long_premium": net_mid + (hedge["premium"] if hedge else 0.0),
            "hedge_strike": hedge and hedge["strike"], "hedge_premium": hedge and hedge["premium"],
            "hedge_key": hedge and hedge.get("key"), "hedge_why": hedge and hedge["why"],
            "key": (q or {}).get("key"), "equity": equity, "real_quote": bool(q and q.get("ltp")), "est_loss": loss_lot * lots,
            "delta": round(delta(spot, strike, t, iv_use, kind), 3),
            "risk_pct": round(loss_lot * lots / equity * 100, 2),
        }, None
    return None, "; ".join(tried) or "no strike fits"


def _cost_share(market, shape, qty, net_mid, hedge, stop_prem, spot_stop, stop_at, e_net, x_net):
    """Charges + slippage of the round trip as a share of the planned loss."""
    long_px = net_mid + (hedge["premium"] if hedge else 0.0)
    _, ef = entry_cost(market, qty, long_px, hedge and hedge["premium"])
    _, xf = exit_cost(market, shape, qty, stop_prem, spot_stop, stop_at)
    slip = ((e_net - net_mid) + (stop_prem - x_net)) * qty
    loss = (e_net - x_net) * qty + ef + xf
    return (ef + xf + slip) / loss if loss > 0 else 1.0


def round_trip_cost_r(market, sym, spot, dist, when, iv, hold_min=60):
    """What one ATM lot really costs in R of the index stop: charges, slippage and
    time decay. The live shadow test uses it so a strategy cannot look good on
    the index while losing on the option."""
    rule = market.underlyings[sym]
    lot = int(rule.get("_live_lot") or rule["lot"])
    strike = round(spot / rule["step"]) * rule["step"]
    exp = rule.get("_live_expiry") or expiry_for(when.astimezone(market.tz).date(), rule, market.holidays)
    t = years_left(when, exp, market.tz)
    prem = bs(spot, strike, t, iv, "CE")
    later = bs(spot, strike, max(t - hold_min * 60 / YEAR, 1e-6), iv, "CE")
    buy, sell = market.fill_price(None, "buy", prem), market.fill_price(None, "sell", later)
    cost = (buy - sell) * lot + market.fees("buy", lot, buy) + market.fees("sell", lot, sell)
    return cost / (abs(delta(spot, strike, t, iv, "CE")) * dist * lot)


def deploy_size(market, shape, sig, spot, now, lot, e_net, equity, cash, p, risk_mult, long_px, short_px):
    """Owner's mode: put ~deploy_pct of the capital to work (many lots) and make
    the stop TIGHT enough that the whole trade still loses at most
    max_trade_risk_pct. A stop tighter than min_stop_atr x ATR sits inside
    normal noise and gets hit for nothing, so lots are reduced until the stop
    is at least that wide. Target = deploy_target_r x the stop distance."""
    o = shape["option"]
    t = years_left(now, dt.date.fromisoformat(o["expiry"]), market.tz)
    dl = abs(delta(spot, o["strike"], t, shape["iv"], o["kind"]))
    if o.get("hedge_strike"):
        dl -= abs(delta(spot, o["hedge_strike"], t, shape["iv"], o["kind"]))
    dl = max(dl, 0.05)
    a = sig.get("atr") or abs(sig["entry"] - sig["stop"]) / max(p.get("stop_atr", 1.5), 0.1)
    cap = min(cash, equity * p["deploy_pct"] / 100.0) * 0.98
    lots = min(int(cap // (e_net * lot)), int(p.get("max_lots", 50)))
    budget = equity * p.get("max_trade_risk_pct", 2.0) / 100.0 * min(1.0, risk_mult)
    while lots >= 1:
        qty = lots * lot
        _, ef = entry_cost(market, qty, long_px, short_px)
        _, xf = exit_cost(market, shape, qty, e_net * 0.9, spot, now)
        per_unit = (budget - ef - xf) / qty
        if per_unit > 0:
            d_spot = 0.85 * per_unit / dl  # 15% kept for theta / IV drift
            if d_spot >= p.get("min_stop_atr", 0.75) * a:
                break
        lots -= 1
    if lots < 1:
        return None
    up = sig["side"] == "long"
    stop_spot = sig["entry"] - d_spot if up else sig["entry"] + d_spot
    tgt = sig["entry"] + p.get("deploy_target_r", 1.5) * d_spot * (1 if up else -1)
    stop_prem = e_net - per_unit
    hold = now + dt.timedelta(minutes=p.get("max_hold_minutes", 120) / 3)
    return {"lots": lots, "qty": qty, "stop_prem": stop_prem, "floor": max(0.05, e_net - per_unit * 1.25),
            "target_prem": prem_now(shape, tgt, hold, market.tz), "spot_stop": stop_spot, "spot_target": tgt,
            "est_loss": per_unit * qty + ef + xf, "risk_pct": round((per_unit * qty + ef + xf) / equity * 100, 2),
            "capital_pct": round(e_net * qty / equity * 100, 1)}


def legs_now(pos, spot, when, tz):
    """(bought leg, sold hedge leg or 0) model prices."""
    o = pos["option"]
    t = years_left(when, dt.date.fromisoformat(o["expiry"]), tz)
    long_ = bs(spot, o["strike"], t, pos["iv"], o["kind"])
    short = bs(spot, o["hedge_strike"], t, pos["iv"], o["kind"]) if o.get("hedge_strike") else 0.0
    return long_, short


def prem_now(pos, spot, when, tz):
    """Net premium of the position per unit (bought leg minus sold hedge)."""
    long_, short = legs_now(pos, spot, when, tz)
    return long_ - short


def hedge_leg(market, sym, kind, strike, sig, spot, t, iv, expiry, step, p, quote, now):
    """Auto hedge = sell a further out-of-the-money option of the same type
    (debit spread). Used when options are EXPENSIVE (high IV: you pay for fear
    that usually fades) or expiry is CLOSE (theta burns fastest). The sold
    strike sits beyond the target, so the planned move is still fully paid."""
    mode = p.get("hedge_mode", "off")
    if mode == "off":
        return None
    days = (expiry - now.astimezone(market.tz).date()).days
    why = []
    if iv >= p.get("hedge_iv", 0.17):
        why.append("IV %.0f%% high" % (iv * 100))
    if days <= p.get("hedge_days", 1):
        why.append("expiry in %d day(s)" % days)
    if mode != "always" and not why:
        return None
    k = int(math.ceil(abs(sig["target"] - strike) / step)) + 1
    hs = strike + k * step if kind == "CE" else strike - k * step
    hq = quote(sym, kind, hs, expiry) if quote else None
    hp = hq["ltp"] if hq and hq.get("ltp") else bs(spot, hs, t, iv, kind)
    if hp < p.get("min_hedge_premium", 2):
        return None
    return {"strike": hs, "premium": hp, "key": (hq or {}).get("key"), "why": ", ".join(why) or "always"}


def entry_cost(market, qty, long_px, short_px=None):
    """(net fill per unit, total fees) for buying the option (+ selling the hedge)."""
    lf = market.fill_price(None, "buy", long_px)
    fees = market.fees("buy", qty, lf)
    if short_px:
        sf = market.fill_price(None, "sell", short_px)
        return lf - sf, fees + market.fees("sell", qty, sf)
    return lf, fees


def exit_cost(market, pos, qty, net_px, spot, when):
    """(net fill per unit, fees) for closing qty: sell the option, buy back the hedge."""
    if pos["option"].get("hedge_strike"):
        _, short = legs_now(pos, spot, when, market.tz)
        long_ = net_px + short
        lf = market.fill_price(None, "sell", long_)
        sf = market.fill_price(None, "buy", short)
        return max(0.05, lf - sf), market.fees("sell", qty, lf) + market.fees("buy", qty, sf)
    f = market.fill_price(None, "sell", net_px)
    return f, market.fees("sell", qty, f)


def check_bar(pos, bar, p, a, close_dt, tz, step):
    """Exit check on one completed index bar. Returns (premium, reason) or None."""
    sp = pos["spot"]
    if carry.carried(pos, bar.t.astimezone(tz).date()):  # stays overnight: only the stop can end it today
        p = dict(p, flatten_last_min=-1440)
    hit = step_exit(sp, bar, p, a, close_dt)
    end = bar.t + step
    if hit:
        spot_px, reason = hit
        return max(0.05, prem_now(pos, spot_px, end, tz)), reason, spot_px
    # premium floor (a fast IV drop / theta can hurt before the index stop)
    worst_spot = bar.l if pos["option"]["kind"] == "CE" else bar.h
    worst = prem_now(pos, worst_spot, end, tz)
    if worst <= pos["floor"]:
        px = pos["floor"]
        if pos.get("at_cost"):  # a stop this close can be jumped over: fill at the open then
            px = max(0.05, min(px, prem_now(pos, bar.o, bar.t, tz)))
        return px, "stop", worst_spot
    lvl = partial_level(pos, p)
    if lvl is not None:
        best = bar.h if sp["side"] == "long" else bar.l
        if (sp["side"] == "long" and best >= lvl) or (sp["side"] == "short" and best <= lvl):
            return max(0.05, prem_now(pos, lvl, end, tz)), "partial", lvl
    if wait_due(pos, p, end):
        px = max(0.05, prem_now(pos, bar.c, end, tz))
        if pos["option"]["lots"] > 1:
            return px, "wait", bar.c
        if p.get("wait_one_lot") == "exit":
            return px, "time", bar.c
    return None


def wait_due(pos, p, now):
    """True when the trade is wait_half_min old and still has not reached its first profit
    level: half the lots go out, once. One lot cannot be halved: it is held with its stop,
    or sold whole when wait_one_lot is "exit"."""
    n = p.get("wait_half_min") or 0
    if not n or pos.get("waited") or pos.get("partial_done"):
        return False
    return (now - dt.datetime.fromisoformat(pos["opened_at"])).total_seconds() >= n * 60


def sweep_add(market, pos, bars, p, a, when, equity):
    """Veteran's add-on: the trade is under water, the index dips BELOW a recent
    swing low (stops there get taken = liquidity sweep) but the 5-min candle
    closes back ABOVE it with a long lower wick (rejection). That is often the
    real low. Then: stop goes just below the sweep, and lots are added ONLY if
    the whole position (old + new lots) still loses at most max_trade_risk_pct
    at the new stop. Mirror image for puts. Once per trade, never after profit
    booking, never blind averaging. Returns a description or None."""
    if not p.get("sweep_add") or pos.get("added") or pos.get("partial_done") or len(bars) < 14:
        return None
    b = bars[-1]
    sp = pos["spot"]
    up = sp["side"] == "long"
    prior = bars[-13:-1]
    rng = b.h - b.l
    if rng <= 0 or a <= 0:
        return None
    if up:
        level = min(x.l for x in prior)
        swept = b.l < level < b.c and b.c > b.o and (min(b.o, b.c) - b.l) >= 0.4 * rng and b.l > sp["stop"]
        new_stop = b.l - 0.25 * a
        in_loss = b.c < sp["entry"]
    else:
        level = max(x.h for x in prior)
        swept = b.h > level > b.c and b.c < b.o and (b.h - max(b.o, b.c)) >= 0.4 * rng and b.h < sp["stop"]
        new_stop = b.h + 0.25 * a
        in_loss = b.c > sp["entry"]
    lw = when.astimezone(market.tz)
    ct = close_time(market.tz)
    close_dt = lw.replace(hour=ct.hour, minute=ct.minute, second=0, microsecond=0)
    when = lw
    if not (swept and in_loss) or (close_dt - when).total_seconds() < 75 * 60:
        return None
    lot = pos["option"]["lot"]
    hold = when + dt.timedelta(minutes=p.get("max_hold_minutes", 120) / 2)
    net_stop = max(0.05, prem_now(pos, new_stop, hold, market.tz))
    now_net = prem_now(pos, b.c, when, market.tz)
    x_net, _ = exit_cost(market, pos, 1, net_stop, new_stop, hold)
    old_loss = (pos["entry"] - x_net) * pos["qty"] + pos.get("entry_fees", 0.0)
    e_net, e_fees = entry_cost(market, lot, *legs_now(pos, b.c, when, market.tz)) if pos["option"].get("hedge_strike") \
        else entry_cost(market, lot, now_net)
    new_lot_loss = (e_net - x_net) * lot + e_fees * 2
    cap = equity * p.get("max_trade_risk_pct", 1.5) / 100.0
    if new_lot_loss <= 0:
        return None
    add = int((cap - old_loss) // new_lot_loss)
    add = min(add, pos["option"]["lots"], int(p.get("max_lots", 10)) - pos["option"]["lots"])
    add = min(add, int(equity * p["max_position_pct"] / 100.0 // (e_net * lot)) - pos["option"]["lots"])
    if add < 1:
        return None
    q = add * lot
    _, fees = entry_cost(market, q, *legs_now(pos, b.c, when, market.tz)) if pos["option"].get("hedge_strike") \
        else entry_cost(market, q, now_net)
    tot = pos["qty"] + q
    pos["entry"] = (pos["entry"] * pos["qty"] + e_net * q) / tot
    pos["entry_fees"] = pos.get("entry_fees", 0.0) + fees
    sp["entry"] = (sp["entry"] * pos["qty"] + b.c * q) / tot
    pos["qty"] = tot
    pos["option"]["lots"] += add
    sp["stop"] = sp["initial_stop"] = new_stop
    pos["initial_stop"] = pos["stop"] = net_stop
    pos["floor"] = min(pos["floor"], net_stop * 0.9)
    pos["added"] = True
    desc = "liquidity sweep %s %.2f and reclaim: stop to %.2f, added %d lot(s)" % (
        "below" if up else "above", level, new_stop, add)
    pos.setdefault("brain_notes", []).append(desc)
    pos["features"]["sweep_add"] = add
    return desc


def partial_level(pos, p):
    """Index level where half the lots are booked (+partial_r x risk), or None."""
    sp = pos["spot"]
    if pos.get("partial_done") or not p.get("partial_r"):
        return None
    r = abs(sp["entry"] - sp["initial_stop"])
    return sp["entry"] + p["partial_r"] * r if sp["side"] == "long" else sp["entry"] - p["partial_r"] * r


def after_partial(pos, p=None, px=None, why="partial"):
    """Half the lots booked (with 1 lot: nothing sold) and the stop moved to entry,
    so the rest can no longer turn into a loss on the index stop. With stop_at_premium the
    rest is also sold when the premium is back at what was paid. why="wait": half goes out
    because the profit never came, and the stop stays where it is. Returns qty sold."""
    sold = pos["option"]["lots"] // 2
    pos["option"]["lots"] -= sold
    if why == "wait":
        pos["waited"] = True
        return sold * pos["option"]["lot"]
    pos["partial_done"] = True
    sp = pos["spot"]
    sp["stop"] = max(sp["stop"], sp["entry"]) if sp["side"] == "long" else min(sp["stop"], sp["entry"])
    pos["floor"] = max(pos["floor"], pos["entry"] * 0.9)
    if p and p.get("stop_at_premium") and (px is None or px > pos["entry"]):
        pos["floor"], pos["at_cost"] = max(pos["floor"], pos["entry"]), True
        pos["stop"] = max(pos.get("stop", 0.0), pos["entry"])
    if not sold and p and p.get("lock_costs"):
        # one lot: nothing was booked, and a stop AT entry still loses the charges and the
        # time decay. Lock a small real gain instead.
        r = abs(sp["entry"] - sp["initial_stop"])
        lvl = sp["entry"] + (0.35 * r if sp["side"] == "long" else -0.35 * r)
        sp["stop"] = max(sp["stop"], lvl) if sp["side"] == "long" else min(sp["stop"], lvl)
    return sold * pos["option"]["lot"]


# --- live tick ---------------------------------------------------------------
def tick(market, store, now=None, log=print, bars=None):
    from .engine import _close_position, _roll_day, apply_capital_change, effective_params, new_state
    from .summary import build_summary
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
        if now >= open_dt - dt.timedelta(minutes=30):
            claude_brain.session_plan(market, store, state, p, lambda: bars or market.fetch_all(market.symbols, now, days=HISTORY_DAYS), now, log)
        log("[%s] before open" % market.name)
        return state
    interval = p["interval_min"]
    step = dt.timedelta(minutes=interval)
    if bars is None:
        bars = market.fetch_all(market.symbols, now, days=HISTORY_DAYS)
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
            if o.get("hedge_strike"):
                hq = market._ltp(o["hedge_key"]) if o.get("hedge_key") and hasattr(market, "_ltp") else None
                if hq is None:
                    _, hq = legs_now(pos, last_spot.get(pos["symbol"], pos["spot"]["entry"]), now, market.tz)
                return max(0.05, q - hq), True
            return q, True
        return prem_now(pos, last_spot.get(pos["symbol"], pos["spot"]["entry"]), now, market.tz), False

    equity = state["balance"] + sum((pp.get("last_price", pp["entry"]) - pp["entry"]) * pp["qty"]
                                    for pp in state["positions"].values())
    _roll_day(state, open_dt.astimezone(market.tz).date().isoformat(), equity)
    brain.roll_week(state, open_dt.astimezone(market.tz), equity)
    state["peak_equity"] = max(state.get("peak_equity") or equity, equity)
    closed, opened = [], []

    today = open_dt.astimezone(market.tz).date()

    def keep(pos, sym, i_end, px):
        """The end-of-day question for one trade: carry it to the next session? The answer is noted."""
        if not p.get("carry") or carry.carried(pos, today):
            return False
        day, hist = split.get(sym, ([], []))
        ok, why = carry.check(market, pos, day[:i_end], hist, reads, px, state["balance"], p, today)
        if ok:
            no = carry.news_block(state, pos["spot"]["side"], now, p) or claude_brain.stance(market, store, p, now)[0]
            ans = None if no else claude_brain.carry_check(market, store, state, p, pos, day[:i_end], hist, reads, px, why, now, log)
            if no or (ans and not ans["hold"]):
                ok, why = False, no or ans["why"]
            elif ans:
                why += "; " + ans["why"]
        if ok:
            carry.apply(market, pos, today)
        state["day"].setdefault("carry", []).append({"t": now.isoformat(), "name": pos["option_name"], "carried": ok, "why": why})
        log("[%s] carry %s: %s (%s)" % (market.name, pos["option_name"], "YES" if ok else "no", why))
        from . import live
        live.say("exec", "%s %s: %s" % ("CARRIED to the next session," if ok else "Not carried overnight,", pos["option_name"], why), now, "go" if ok else None)
        return ok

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
            if hit and hit[1] in ("partial", "wait"):
                q = after_partial(pos, p, hit[0], hit[1])
                if q:
                    fill, fees = exit_cost(market, pos, q, hit[0], hit[2], b.t + step)
                    closed.append(_close_position(market, store, state, sym, fill, fees,
                                                  hit[1], (b.t + step).isoformat(), p, qty=q))
                hit = None
                continue
            if hit and hit[1] == "eod" and keep(pos, sym, i - len(hist) + 1, hit[0]):
                hit = None
                continue
            if hit:
                hit = (hit[0], hit[1], (b.t + step).isoformat(), hit[2])
                break
            eq_now = state["balance"]
            note = sweep_add(market, pos, allb[:i + 1], p, atr(allb[max(0, i - p["atr_n"]):i + 1], p["atr_n"]),
                             b.t + step, eq_now)
            if note:
                log("[%s] ADD %s: %s" % (market.name, pos["option_name"], note))
        if not hit:
            px, real = mark(pos)
            s = last_spot.get(sym)
            sp = pos["spot"]
            up = sp["side"] == "long"
            lvl = partial_level(pos, p)
            s_use = s if s is not None else sp["entry"]
            if s is not None and lvl is not None and ((up and s >= lvl) or (not up and s <= lvl)):
                q = after_partial(pos, p, px)
                if q:
                    fill, fees = exit_cost(market, pos, q, px, s_use, now)
                    closed.append(_close_position(market, store, state, sym, fill, fees,
                                                  "partial", now.isoformat(), p, qty=q))
            if s is not None and ((up and s <= sp["stop"]) or (not up and s >= sp["stop"])):
                hit = (px, "stop", now.isoformat(), s_use)
            elif s is not None and ((up and s >= sp["target"]) or (not up and s <= sp["target"])):
                hit = (px, "target", now.isoformat(), s_use)
            elif px <= pos["floor"] or (real and px <= pos["stop"]):
                # hard money stop on the REAL premium: the planned max loss is honoured even
                # when the option falls faster than the index (IV drop, wide bid/ask, hedge leg)
                hit = (px, "stop", now.isoformat(), s_use)
            elif now >= close_dt - dt.timedelta(minutes=p["flatten_last_min"]) and not carry.carried(pos, today) \
                    and not keep(pos, sym, len(day), px):
                hit = (px, "eod", now.isoformat(), s_use)
            pos["last_price"] = px
            pos["price_source"] = "upstox" if real else "model"
        if hit:
            px, reason, when, spot_x = hit
            fill, fees = exit_cost(market, pos, pos["qty"], px, spot_x, dt.datetime.fromisoformat(when))
            closed.append(_close_position(market, store, state, sym, fill, fees, reason, when, p))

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
    try:
        from . import shadow
        shadow.update(market, store, state, {k: (d, h) for k, (d, h) in split.items()}, p, csplit, spec,
                      open_dt, close_dt, now, log)
    except Exception as e:
        log("[%s] shadow error: %r" % (market.name, e))
    vmult, vnote = analysis.vix_mult(reads, p)
    if now < close_dt - dt.timedelta(minutes=p.get("no_entries_last_min", 60)):
        claude_brain.mark_start(market, store, p, now)
        claude_brain.session_plan(market, store, state, p, lambda: bars, now, log)  # if the pre-market one was missed
        claude_brain.watch_events(market, store, state, p, split, reads, now, log)
    cl_block, cl_mult, cl_note = claude_brain.stance(market, store, p, now)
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
            if ok and cl_block:
                ok, why = False, cl_block
            sk = state["day"].setdefault("signals_skipped", {})
            if not ok:
                sk[why] = sk.get(why, 0) + 1
                note_decision(state, sym, sig, "skipped", why)
                continue
            g = risk_guard(state, sig, None, p)
            if g:
                sk[g] = sk.get(g, 0) + 1
                note_decision(state, sym, sig, "skipped", g)
                continue
            used = sum(pp["entry"] * pp["qty"] for pp in state["positions"].values())
            o_pnl, o_used = pool.others(market, store)  # shared capital pool (stocks + F&O)
            iv, cash = iv_at(reads, market.underlyings[sym]), state["balance"] + o_pnl - used - o_used
            quote = getattr(market, "option_quote", None)
            if cl_note:
                dec["notes"] = dec["notes"] + [cl_note]
            mult = dec["risk_mult"] * vmult * cl_mult
            order, why = plan_trade(market, sym, sig, now, iv, equity + o_pnl, cash, p, mult, quote)
            if not order:
                sk["1 lot too risky"] = sk.get("1 lot too risky", 0) + 1
                note_decision(state, sym, sig, "skipped", "no strike fits the risk limit")
                log("[%s] skip %s: %s" % (market.name, sym, why))
                continue
            g = risk_guard(state, sig, order, p)
            if g:
                sk[g] = sk.get(g, 0) + 1
                note_decision(state, sym, sig, "skipped", g)
                log("[%s] skip %s: %s" % (market.name, sym, g))
                continue
            chk = claude_brain.final_check(market, store, state, p, sig, day, hist, reads, reg, now, order, log)
            if chk:
                why = None if chk["take"] else chk["why"]
                if not why:  # fresh price, Claude's levels, and the normal sizing rules again
                    fresh = (market.index_ltp() if hasattr(market, "index_ltp") else {}).get(sym) or latest
                    if not claude_brain.rebase(sig, fresh):
                        why = "price moved too far during the Claude check"
                    else:
                        order, no = plan_trade(market, sym, sig, now, iv, equity + o_pnl, cash, p,
                                               mult * chk["risk_mult"], quote)
                        why = risk_guard(state, sig, order, p) if order else "Claude's stop does not fit the risk limit (%s)" % no
                if why:
                    sk["Claude check"] = sk.get("Claude check", 0) + 1
                    note_decision(state, sym, sig, "skipped", why)
                    continue
                dec["risk_mult"] = round(dec["risk_mult"] * chk["risk_mult"], 3)
                dec["notes"] = dec["notes"] + [chk["why"]]
            pos = _new_position(market, sym, sig, order, reg, mood, dec, p, now.isoformat(), info.get(sym, {}), vnote)
            state["positions"][sym] = pos
            state["day"]["trades"] += 1
            state["day"]["traded_symbols"].append(sym)
            opened.append(pos)
            note_decision(state, sym, sig, "TRADE", "%s: %s" % (p.get("lab_active") or p["setup"], pos["option_name"]))

    equity = state["balance"] + sum((pp.get("last_price", pp["entry"]) - pp["entry"]) * pp["qty"]
                                    for pp in state["positions"].values())
    state["equity"] = round(equity, 4)
    state["last_tick"] = now.isoformat()
    store.append("equity.jsonl", {"t": now.isoformat(), "equity": round(equity, 4),
                                  "balance": round(state["balance"], 4), "open": len(state["positions"])})
    from .monitor import observe
    observe(market, store, state, p, now, split, (open_dt, close_dt), closed, opened, _old_gate, log, csplit)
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
    fill, entry_fees = entry_cost(market, o["qty"], o["long_premium"], o.get("hedge_premium"))
    name = "%s %s %d %s" % (sym, dt.date.fromisoformat(o["expiry"]).strftime("%d%b").upper(), o["strike"], o["kind"])
    if o.get("hedge_strike"):
        name += " (hedged: sold %d %s)" % (o["hedge_strike"], o["kind"])
    rp = brain.regime_params(p, reg) or p
    return {
        "id": uuid.uuid4().hex[:12], "symbol": sym, "side": "long", "qty": o["qty"],
        "entry": fill, "entry_fees": entry_fees,
        "stop": o["stop_prem"], "initial_stop": o["stop_prem"], "target": o["target_prem"], "floor": o["floor"],
        "iv": o["iv"], "option": {k: o.get(k) for k in ("kind", "strike", "expiry", "lot", "lots", "key", "view", "delta",
                                                "hedge_strike", "hedge_key")},
        "option_name": name, "price_source": "upstox" if o["real_quote"] else "model",
        "spot": {"side": sig["side"], "entry": sig["entry"], "stop": o.get("spot_stop", sig["stop"]),
                 "initial_stop": o.get("spot_stop", sig["stop"]),
                 "target": o.get("spot_target", sig["target"]), "opened_at": sig["bar_time"],
                 "trail_atr": max(rp.get("trail_atr", 0.0), p.get("opt_trail_atr", 0.0)),
                 "trail_start_r": min(rp.get("trail_start_r", 1.0), p.get("opt_trail_start_r", 1.0))},
        "opened_at": sig["bar_time"], "last_bar": sig["bar_time"], "last_price": fill,
        "features": dict(sig["features"], regime=reg, mood=mood, risk_mult=dec["risk_mult"], option=name,
                         view=o["view"], iv=round(o["iv"] * 100, 2), risk_pct=o["risk_pct"],
                         hedged=bool(o.get("hedge_strike")), hedge_why=o.get("hedge_why"),
                         capital_used_pct=round(o["premium"] * o["qty"] / max(1.0, o.get("equity", 1.0)) * 100, 1), **info),
        "brain_notes": dec["notes"] + ([vnote] if vnote else []), "mc": None, "broker": "sim",
        "params_version": p.get("_version", 0), "partial_r": p.get("partial_r", 0),
    }


def risk_guard(state, sig, order, p):
    """Pool-level guards a seasoned trader keeps: (1) NIFTY, BANKNIFTY and SENSEX
    move together, so only max_same_side positions in one direction at a time;
    (2) realised loss today + what the open trades can still lose + this trade's
    planned loss must fit inside the daily loss limit. Returns why-not or None."""
    same = sum(1 for pp in state["positions"].values() if pp["spot"]["side"] == sig["side"])
    if same >= p.get("max_same_side", 1):
        return "same direction already open (indices move together)"
    if order is None:
        return None
    start = state["day"].get("start_equity") or 1
    lost = max(0.0, -state["day"].get("realized", 0.0)) / start * 100
    open_risk = sum((pp.get("features") or {}).get("risk_pct", 0) or 0 for pp in state["positions"].values())
    if lost + open_risk + (order.get("risk_pct") or 0) > p.get("daily_loss_limit_pct", 2.0) + 1e-9:
        return "daily loss budget used (%.1f%% lost + %.1f%% at risk)" % (lost, open_risk)
    return None


# --- backtest ----------------------------------------------------------------
def backtest(market, bars_by_sym, params, days=None, capital=None):
    p = merged(params)
    step = dt.timedelta(minutes=p["interval_min"])
    balance = capital or market.capital
    trades = []
    kept, held = {"week": {}, "peak": balance}, {}  # held: trades carried overnight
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
        state = {"positions": held, "day": {"date": str(day), "start_equity": balance, "realized": 0.0, "trades": 0,
                                          "traded_symbols": [], "consecutive_losses": 0, "halted": None},
                 "week": kept["week"]}
        if held:
            vix = [b for b in (csplit.get("VIX") or ([], []))[0]][:1]
            for sym, pos in held.items():      # the night's change in fear reprices the option
                if vix:
                    pos["iv"] = vix[0].o / 100.0 * market.underlyings[sym].get("iv_x", 1.0)
        brain.roll_week(state, open_dt.astimezone(market.tz), balance)
        for t in sorted(times):
            reads = analysis.reads_at(csplit, t, market.tz)
            for sym in list(state["positions"]):
                h, td = per.get(sym, ([], []))
                i = next((k for k, b in enumerate(td) if b.t == t), None)
                pos = state["positions"][sym]
                if i is None or t < dt.datetime.fromisoformat(pos["opened_at"]):
                    continue
                allb = h + td[:i + 1]
                hit = check_bar(pos, td[i], p, atr(allb[-(p["atr_n"] + 1):], p["atr_n"]), close_dt, market.tz, step)
                part_q = None
                if hit and hit[1] in ("partial", "wait"):
                    part_q = after_partial(pos, p, hit[0], hit[1])
                    if not part_q:
                        hit = None  # 1 lot: only the stop moved to entry
                if hit and hit[1] == "eod" and p.get("carry"):  # by the rules only: old news and AI answers are not stored
                    ok, _ = carry.check(market, pos, td[:i + 1], h, reads, hit[0], balance, p, day)
                    if ok:
                        carry.apply(market, pos, day)
                        continue
                if not hit:
                    sweep_add(market, pos, allb, p, atr(allb[-(p["atr_n"] + 1):], p["atr_n"]), t + step, balance)
                if hit:
                    q = part_q or pos["qty"]
                    px, xf = exit_cost(market, pos, q, hit[0], hit[2], t + step)
                    ef = pos["entry_fees"] * q / pos["qty"]
                    fees = ef + xf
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
                    if not (part_q and net < 0):  # half a trade is not a losing trade yet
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
                dec = brain.decide(state, p, reg, trades[-20:], balance, kept["peak"])
                if not dec["allow"]:
                    continue
                vm, _ = analysis.vix_mult(reads, p)
                used = sum(q["entry"] * q["qty"] for q in state["positions"].values())
                when = t + step
                order, _ = plan_trade(market, sym, sig, when, iv_at(reads, market.underlyings[sym]), balance,
                                      balance - used, p, dec["risk_mult"] * vm)
                if not order or risk_guard(state, sig, order, p):
                    continue
                state["positions"][sym] = _new_position(market, sym, sig, order, reg, None, dec, p,
                                                        when.isoformat(), inf)
                state["day"]["trades"] += 1
                state["day"]["traded_symbols"].append(sym)
        kept["week"] = state["week"]
        kept["peak"] = max(kept["peak"], balance)
        held = {k: v for k, v in state["positions"].items() if carry.carried(v, day)}
    return trades
