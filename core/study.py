"""The big study: every setup on every 5-minute candle since 2022 (India only).

1. scan(): for each index / stock and each day, take every signal of every setup,
   write down the chart at that moment (core/features.py) and what the trade would
   really have made after costs, under a few exit plans. Index signals are priced
   as the ATM option the bot would buy (model premium from India VIX, slippage,
   charges, time decay), because an index move that does not beat those is a loss.
2. learn(): three time blocks that never mix.
     learn  - find the exit plan and the filters
     check  - keep only what helps here too
     exam   - looked at once, at the end; this decides
A setup is "proven" only if it makes money after costs in all three.
"""

from __future__ import annotations

import datetime as dt
import multiprocessing as mp
import os

from . import analysis, features
from .bars import Bar
from .exits import step_exit
from .indicators import atr
from .strategy import find_signal, merged

EXITS = {  # name -> overrides of the live exit rules (stop_x scales the setup's own stop)
    "2R, 2 hours": {"target_r": 2.0, "max_hold_minutes": 120, "trail": 0.0, "stop_x": 1.0},
    "3R, till close": {"target_r": 3.0, "max_hold_minutes": 400, "trail": 0.0, "stop_x": 1.0},
    "trail, till close": {"target_r": 50.0, "max_hold_minutes": 400, "trail": 2.5, "stop_x": 1.0},
    "wide stop, 2R, till close": {"target_r": 2.0, "max_hold_minutes": 400, "trail": 0.0, "stop_x": 2.0},
    "wide stop, trail": {"target_r": 50.0, "max_hold_minutes": 400, "trail": 3.5, "stop_x": 2.0},
}
COOLDOWN = 6  # candles before the same setup may signal again on the same chart


def base_params(market, p):
    """The live rules with every optional filter off: the study decides what comes back."""
    return merged(dict(p, require_trend_agree=False, rsi_exhaust=0, liquidity_target=False, index_gate=False,
                       filters=None, no_entries_first_min=15, no_entries_last_min=75, min_volume_x=0, entries_paused=False,
                       require_structure=False, require_candle=False, skip_fake=False, min_mc_prob=0))


def net_r(market, sym, side, entry, dist, exit_px, t0, t1, vix0, vix1):
    """Result in R after every cost. 1R = what the plan loses at the stop, before costs."""
    sgn = 1 if side == "long" else -1
    if not getattr(market, "options_engine", False):
        qty = max(1, int(1000.0 / dist))  # Rs 1,000 at risk, like the live stock trades
        qty = min(qty, int(300000 / entry) or 1)
        buy, sell = ("buy", "sell") if side == "long" else ("sell", "buy")
        e, x = market.fill_price(sym, buy, entry), market.fill_price(sym, sell, exit_px)
        fees = market.fees(buy, qty, e, sym) + market.fees(sell, qty, x, sym)
        return ((x - e) * sgn * qty - fees) / (dist * qty)
    from .options import bs, delta, expiry_for, years_left
    rule = market.underlyings[sym]
    kind = "CE" if side == "long" else "PE"
    strike = round(entry / rule["step"]) * rule["step"]
    exp = expiry_for(t0.astimezone(market.tz).date(), rule, market.holidays)
    iv0, iv1 = vix0 / 100 * rule.get("iv_x", 1.0), vix1 / 100 * rule.get("iv_x", 1.0)
    y0, y1 = years_left(t0, exp, market.tz), years_left(t1, exp, market.tz)
    dl = abs(delta(entry, strike, y0, iv0, kind))
    lots = max(1, int(2000.0 / (dl * dist * rule["lot"])))
    q = lots * rule["lot"]
    e = market.fill_price(None, "buy", bs(entry, strike, y0, iv0, kind))
    x = market.fill_price(None, "sell", bs(exit_px, strike, y1, iv1, kind))
    return ((x - e) * q - market.fees("buy", q, e) - market.fees("sell", q, x)) / (dl * dist * q)


def _follow(market, sym, sig, hist_day, j, p, close_dt, plan):
    """Walks the candles after the signal under one exit plan: (exit price, exit time, bar index)."""
    d = abs(sig["entry"] - sig["stop"]) * plan["stop_x"]
    s = 1 if sig["side"] == "long" else -1
    tgt = sig["entry"] + s * d * plan["target_r"]
    if sig["features"].get("revert_to") and plan["target_r"] <= 3:
        tgt = sig["features"]["revert_to"]
    pos = {"side": sig["side"], "entry": sig["entry"], "stop": sig["entry"] - s * d, "initial_stop": sig["entry"] - s * d,
           "target": tgt, "opened_at": sig["bar_time"], "trail_atr": plan["trail"], "trail_start_r": 1.0}
    q = dict(p, max_hold_minutes=plan["max_hold_minutes"])
    for i in range(j + 1, len(hist_day)):
        hit = step_exit(pos, hist_day[i], q, sig["atr"], close_dt)
        if hit:
            return hit[0], hist_day[i].t + dt.timedelta(minutes=5), i, d
    return hist_day[-1].c, close_dt, len(hist_day) - 1, d


_W = {}


def _scan_days(chunk):
    m, p, bars, setups = _W["m"], _W["p"], _W["bars"], _W["setups"]
    spec = m.config.get("context") or {}
    rows = []
    for day in chunk:
        sess = m.session_for_day(day)
        if not sess:
            continue
        o, c = sess
        cut = {}
        for k, (days, idx) in _W["index"].items():
            if day in idx:
                i = idx[day]
                cut[k] = (days[i][1], [b for _, d in days[max(0, i - 12):i] for b in d][-800:])
        ctx = {k[1:]: v for k, v in cut.items() if k.startswith("@")}
        vix = {b.t: b.c for b in ctx.get("VIX", ([], []))[0]}
        reads = {}
        for sym in (k for k in cut if not k.startswith("@")):
            day_bars, hist = cut[sym]
            if len(hist) < 500 or len(day_bars) < 60:
                continue
            last = {}
            for j in range(2, len(day_bars) - 15):
                t = day_bars[j].t
                for s in setups:
                    if j - last.get(s, -99) < COOLDOWN:
                        continue
                    q = dict(p, setup=s)
                    needs = s == "smart"
                    if needs and t not in reads:
                        reads[t] = analysis.reads_at(ctx, t, m.tz)
                    try:
                        sig = find_signal(sym, day_bars[:j + 1], hist, q, o, c, m.tz, m.spread(sym, day_bars[j].c),
                                          analysis.ctx_for(spec, sym, reads[t]) if needs else None)
                    except (ValueError, ZeroDivisionError, IndexError):
                        continue
                    if not sig:
                        continue
                    last[s] = j
                    if t not in reads:
                        reads[t] = analysis.reads_at(ctx, t, m.tz)
                    f = features.describe(sig, day_bars[:j + 1], hist, m.tz, o, analysis.ctx_for(spec, sym, reads[t]))
                    v0 = vix.get(t) or f["vix"]
                    res = []
                    for plan in EXITS.values():
                        px, t1, i1, d = _follow(m, sym, sig, day_bars, j, p, c, plan)
                        res.append(round(net_r(m, sym, sig["side"], sig["entry"], d, px, t + dt.timedelta(minutes=5), t1,
                                               v0, vix.get(day_bars[i1].t) or v0), 3))
                    rows.append([day.isoformat(), sym, s, sig["side"]] + res + [f[k] for k in features.INFO])
    return rows


COLUMNS = ["date", "symbol", "setup", "side"] + ["r:" + k for k in EXITS] + list(features.INFO)


def scan(market, p, bars, setups, log=print):
    """Every signal of every setup as a row (see COLUMNS)."""
    index = {}
    for k, bl in bars.items():
        days = sorted(analysis._by_day(bl, market.tz).items())
        index[k] = (days, {d: i for i, (d, _) in enumerate(days)})
    alld = sorted({d for k, (ds, _) in index.items() if not k.startswith("@") for d, _ in ds})
    _W.update(m=market, p=base_params(market, p), bars=bars, setups=setups, index=index)
    n = os.cpu_count() or 1
    chunks = [alld[i:i + 8] for i in range(0, len(alld), 8)]
    out, t0 = [], dt.datetime.now()
    with mp.get_context("fork").Pool(n) as pool:
        for i, rows in enumerate(pool.imap(_scan_days, chunks)):
            out += rows
            if i % 20 == 0:
                log("[study %s] %d/%d day blocks, %d signals, %s" % (market.name, i, len(chunks), len(out), dt.datetime.now() - t0))
    return out


# --- the whole book, in rupees ----------------------------------------------------------
_P = {}


def _year_run(job):
    from . import backtest
    i, y = job
    m, bars, variants = _P["m"], _P["bars"], _P["variants"]
    a, b = dt.date(y, 1, 1), dt.date(y, 12, 31)
    lo = a - dt.timedelta(days=25)
    cut = {k: [x for x in bl if lo <= x.t.date() <= b] for k, bl in bars.items()}
    days = [d for d in backtest._days(m, {k: v for k, v in cut.items() if not k.startswith("@")}) if d >= a]
    tr = backtest.run(m, cut, variants[i], days)
    return [(t["exit_time"], t["pnl"], t["r"], t["symbol"], (t.get("features") or {}).get("setup"), t["reason"]) for t in tr]


def portfolio(market, bars, variants, log=print):
    """Replays the real book (lots, position limits, daily stops, charges) year by year, each
    year starting with the full capital. variants: {label: params}."""
    years = sorted({b.t.year for b in next(iter(bars.values()))})
    last = max(b.t for b in next(iter(bars.values()))).date()
    if last < dt.date(last.year, 6, 30):
        years = years[:-1]  # a few weeks are not a year yet
    names = list(variants)
    _P.update(m=market, bars=bars, variants=[variants[n] for n in names])
    jobs = [(i, y) for i in range(len(names)) for y in years]
    with mp.get_context("fork").Pool(os.cpu_count() or 1) as pool:
        res = pool.map(_year_run, jobs, chunksize=1)
    out = {}
    for (i, y), tr in zip(jobs, res):
        eq = peak = market.capital
        dd = 0.0
        for t in tr:
            eq += t[1]
            peak = max(peak, eq)
            dd = max(dd, (peak - eq) / market.capital * 100)
        up, dn = sum(t[1] for t in tr if t[1] > 0), -sum(t[1] for t in tr if t[1] < 0)
        out.setdefault(names[i], {})[str(y)] = {"trades": len(tr), "return_pct": round((eq / market.capital - 1) * 100, 2),
                                               "max_dd_pct": round(dd, 2), "pf": round(up / dn, 2) if dn else 0.0,
                                               "avg_r": round(sum(t[2] for t in tr) / len(tr), 3) if tr else 0.0, "win": round(sum(t[1] > 0 for t in tr) / len(tr) * 100, 1) if tr else 0.0}
    for n in names:
        log("[book] %-60s %s" % (n, " | ".join("%s n=%d %+.3fR %+.1f%% dd%.1f pf%.2f" % (
            y, v["trades"], v["avg_r"], v["return_pct"], v["max_dd_pct"], v["pf"]) for y, v in out[n].items())))
    return out
