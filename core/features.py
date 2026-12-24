"""One description of the chart at the moment of a signal, used by BOTH the
multi-year study (core/study.py) and the live bot, so a filter that was proven
on history means exactly the same thing in a live trade.

Every value looks at completed bars only. Directional values are turned to the
trade's side: positive = agrees with the trade, negative = against it.
"""

from __future__ import annotations

from . import analysis, candles, pa, smc
from .bars import resample
from .indicators import atr, ema, rsi

# name -> what it means, in plain words (shown on the dashboard)
INFO = {
    "mins": "minutes since the market opened", "weekday": "day of the week (0 = Monday)",
    "vix": "India VIX level", "vix_chg": "India VIX change today (%)",
    "atr_x": "candle size now vs the last days", "adx": "trend strength (ADX)",
    "gap": "opening gap in the trade's direction (%)", "range_used": "share of a normal day's range already used",
    "from_open": "move since the open in the trade's direction (in day ranges)",
    "vwap_d": "distance from the day's average price, trade's direction (ATR)",
    "rsi_d": "RSI above/below 50 in the trade's direction", "ema_d": "EMA 9/21 trend agrees", "st_d": "Supertrend agrees",
    "s15": "15-minute structure agrees", "s60": "1-hour structure agrees",
    "smc_int": "last internal break of structure agrees", "smc_swing": "last major break of structure agrees",
    "choch": "the last structure break was a change of character", "zone": "0 = discount, 1 = premium (for this side)",
    "in_ob": "price is at an order block", "in_fvg": "price is at a fair value gap",
    "sweep": "stops were swept just before, in favour", "room_r": "free road to the next liquidity (in R)",
    "pday_d": "yesterday closed in the trade's direction", "nr7": "yesterday was the quietest day of 7",
    "beyond_pd": "already beyond yesterday's high/low", "week_d": "5-day direction agrees",
    "idx_d": "the other index agrees", "body": "signal candle body share", "candle": "confirming candle pattern",
    "rvol": "volume vs normal for this time of day",
}


def adx(bars, n=14):
    """Wilder's ADX on the last bars; 0 when there are too few."""
    if len(bars) < 2 * n + 2:
        return 0.0
    tr = pdm = ndm = 0.0
    dx = []
    val = None
    for i in range(1, len(bars)):
        b, q = bars[i], bars[i - 1]
        up, dn = b.h - q.h, q.l - b.l
        t = max(b.h - b.l, abs(b.h - q.c), abs(b.l - q.c))
        p1, n1 = (up if up > dn and up > 0 else 0.0), (dn if dn > up and dn > 0 else 0.0)
        if i <= n:
            tr, pdm, ndm = tr + t, pdm + p1, ndm + n1
            if i < n:
                continue
        else:
            tr, pdm, ndm = tr - tr / n + t, pdm - pdm / n + p1, ndm - ndm / n + n1
        s = pdm + ndm
        d = 100 * abs(pdm - ndm) / s if s > 0 and tr > 0 else 0.0
        if val is None:
            dx.append(d)
            if len(dx) == n:
                val = sum(dx) / n
        else:
            val = (val * (n - 1) + d) / n
    return val or 0.0


def _daily(hist, tz):
    """[(open, high, low, close)] of the earlier sessions, oldest first."""
    def calc():
        return [(d[0].o, max(b.h for b in d), min(b.l for b in d), d[-1].c)
                for _, d in sorted(analysis._by_day(hist, tz).items()) if len(d) >= 30]
    return analysis._memo(analysis._ckey("daily", hist), calc)


def describe(sig, day, hist, tz, open_dt, ctx=None):
    """{feature: number} for a signal dict from core/strategy."""
    d = 1 if sig["side"] == "long" else -1
    hist = (hist or [])[-800:]  # the study and the live bot must see the same past
    last, a, px = day[-1], sig["atr"], sig["entry"]
    comb = hist[-300:] + day
    closes = [b.c for b in comb[-200:]]
    days = _daily(hist, tz) if hist else []
    f = {"mins": (last.t - open_dt).total_seconds() / 60 + 5, "weekday": last.t.astimezone(tz).weekday(),
         "adx": adx(comb[-90:]), "atr_x": 1.0, "gap": 0.0, "range_used": 0.0, "from_open": 0.0, "pday_d": 0, "nr7": 0,
         "beyond_pd": 0, "week_d": 0}
    old = hist[-375:]
    if len(old) > 50:
        base = sum(b.h - b.l for b in old) / len(old)
        f["atr_x"] = a / base if base > 0 else 1.0
    if days:
        o, h, l, c = days[-1]
        adr = sum(x[1] - x[2] for x in days[-10:]) / len(days[-10:])
        f["gap"] = (day[0].o / c - 1) * 100 * d
        f["range_used"] = (max(b.h for b in day) - min(b.l for b in day)) / adr if adr else 0.0
        f["from_open"] = (px - day[0].o) * d / adr if adr else 0.0
        f["pday_d"] = (1 if c > o else -1) * d
        r7 = [x[1] - x[2] for x in days[-7:]]
        f["nr7"] = int(len(r7) == 7 and r7[-1] == min(r7))
        f["beyond_pd"] = int(px > h if d > 0 else px < l)
        if len(days) >= 6:
            f["week_d"] = (1 if c > days[-6][3] else -1) * d
    vol = any(b.v for b in day)
    w = [(b.v if vol else 1.0) for b in day]
    vw = sum((b.h + b.l + b.c) / 3 * x for b, x in zip(day, w)) / (sum(w) or 1.0)
    f["vwap_d"] = (px - vw) * d / a if a else 0.0
    f["rsi_d"] = (rsi(closes) - 50) * d
    f["ema_d"] = (1 if ema(closes, 9)[-1] > ema(closes, 21)[-1] else -1) * d
    f["st_d"] = analysis.supertrend(comb[-120:])[0] * d
    sgn = {"up": 1, "down": -1}
    f["s15"] = sgn.get(pa.structure(resample(comb, 15)), 0) * d
    f["s60"] = sgn.get(pa.structure(resample(hist[-800:] + day, 60), k=1), 0) * d
    m3, m8 = smc.market_structure(comb[-160:], 3), smc.market_structure(comb[-300:], 8)
    f["smc_int"], f["smc_swing"] = m3["trend"] * d, m8["trend"] * d
    f["choch"] = int(bool(m3["events"]) and m3["events"][-1]["kind"] == "choch")
    lo, hi = smc.dealing_range(comb)
    z = (px - lo) / (hi - lo) if hi > lo else 0.5
    f["zone"] = z if d > 0 else 1 - z
    f["in_ob"] = int(any(e["dir"] == d and e["ob"] and last.l <= e["ob"][1] and last.h >= e["ob"][0] for e in m3["events"][-3:]))
    want = "bullish" if d > 0 else "bearish"
    f["in_fvg"] = int(any(k == want and last.l <= gh + 0.25 * a and last.h >= gl - 0.25 * a
                          for k, gl, gh in smc.fair_value_gaps(comb[:-1], a)))
    sw = smc.last_sweep(comb[-40:], n=8)
    f["sweep"] = 0 if not sw else (1 if ("bullish" in sw["side"]) == (d > 0) else -1)
    dist = abs(px - sig["stop"])
    lv = smc.next_liquidity(comb, sig["side"], px, min_dist=0.3 * dist)
    f["room_r"] = min(9.0, abs(lv - px) / dist) if lv is not None and dist else 9.0
    f["body"] = abs(last.c - last.o) / max(last.h - last.l, 1e-9)
    f["candle"] = int(bool(candles.confirms(day, sig["side"])))
    _, bar_r = analysis.rel_volume(day, hist, tz)
    f["rvol"] = bar_r if bar_r is not None else 1.0
    idx, vix = (ctx or {}).get("index"), (ctx or {}).get("vix")
    f["idx_d"] = {"bullish": 1, "bearish": -1}.get((idx or {}).get("bias"), 0) * d
    f["vix"] = vix["price"] if vix else 14.0
    f["vix_chg"] = vix["chg_pct"] if vix else 0.0
    return {k: round(float(v), 4) for k, v in f.items()}


OPS = {">=": lambda x, v: x >= v, "<=": lambda x, v: x <= v}


def passes(f, rules):
    """rules: [[feature, ">=" or "<=", number], ...]; all must hold."""
    return all(OPS[op](f[k], v) for k, op, v in rules)
