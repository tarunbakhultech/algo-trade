"""What a daily chart says about a stock, computed the same way in the backtest and live.

chart(rows) turns one stock's candles into arrays, one value per day; the value on a day
uses that day's close and earlier candles only. market(...) lines all stocks up on one
calendar and adds what needs a comparison between stocks (momentum rank, size, risk rank).
"""

from __future__ import annotations

import datetime as dt

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as windows

from core import smc
from core.bars import Bar

T0 = dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)
STOP_ATR = 2.5
MIN_BARS = 260

# name on the dashboard -> boolean array; every one is judged by invest/study.py before it may score
IDEAS = {
    "Breakout: 50 din ka high, volume ke saath": "breakout50",
    "VCP: range sikudti hui, high ke paas": "vcp",
    "Pullback: uptrend mein 20 EMA se uchhal": "pullback",
    "Supertrend upar": "supertrend",
    "200 DMA ke upar": "above200",
    "52 hafte ke high ke 10% andar": "near_high",
    "SMC: structure upar (BOS)": "structure",
    "SMC: taaza CHoCH upar": "choch",
    "SMC: order block retest": "ob_retest",
    "SMC: fair value gap retest": "fvg_retest",
    "SMC: liquidity sweep": "sweep",
    "SMC: discount zone": "discount",
    "SMC: agli liquidity tak 1.5R jagah": "room",
    "Dip: 10-35% gira, ab palat raha hai": "dip_turn",
    "Volume dhamaka, hari candle": "volume_surge",
    "Bullish engulfing": "engulfing",
}


def roll_mean(x, n):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def roll(fn, x, n):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        out[n - 1:] = fn(windows(x, n), axis=1)
    return out


def shift(x, n=1):
    out = np.full(len(x), np.nan)
    if len(x) > n:
        out[n:] = x[:-n]
    return out


def ema(x, n):
    k, e, out = 2.0 / (n + 1), None, []
    for v in x.tolist():
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return np.array(out)


def supertrend(h, l, c, atr, mult=3.0):
    up, lo, d, out = None, None, 1, []
    mid = (h + l) / 2
    prev = None
    for m, a, cl in zip(mid.tolist(), atr.tolist(), c.tolist()):
        if a != a:
            out.append(False)
            prev = cl
            continue
        u, w = m + mult * a, m - mult * a
        up = u if up is None or u < up or prev > up else up
        lo = w if lo is None or w > lo or prev < lo else lo
        d = 1 if cl > up else -1 if cl < lo else d
        out.append(d > 0)
        prev = cl
    return np.array(out)


def recent(flag, n):
    """True when the flag was on in any of the last n days."""
    c = np.cumsum(np.insert(flag.astype(np.int32), 0, 0))
    i = np.arange(1, len(flag) + 1)
    return c[i] - c[np.maximum(0, i - n)] > 0


def _structure(o, h, l, c):
    n = len(c)
    bars = [Bar(T0 + dt.timedelta(days=i), *x) for i, x in enumerate(zip(o.tolist(), h.tolist(), l.tolist(), c.tolist()))]
    ev = smc.market_structure(bars, 3)["events"]
    smc._MS.clear()  # its cache is meant for a handful of charts, not for 2,000 stocks
    trend, choch, ob_lo, ob_hi = np.zeros(n), np.zeros(n, bool), np.full(n, np.nan), np.full(n, np.nan)
    for a, b in zip(ev, ev[1:] + [{"i": n}]):
        i, j = a["i"], b["i"]
        trend[i:j] = a["dir"]
        if a["dir"] > 0:
            if a["kind"] == "choch":
                choch[i] = True
            if a["ob"]:
                ob_lo[i + 1:j], ob_hi[i + 1:j] = a["ob"]
    return trend, choch, ob_lo, ob_hi


def chart(rows):
    """{feature: array} for one stock, or None when it is too young."""
    if len(rows) < MIN_BARS:
        return None
    _, o, h, l, c, v = np.array(rows, dtype=float).T
    pc = shift(c)
    with np.errstate(all="ignore"):
        tr = np.fmax(h - l, np.fmax(np.abs(h - pc), np.abs(l - pc)))
        atr = roll_mean(tr, 14)
        ret = np.nan_to_num(c / pc - 1)
        lr = np.log1p(np.clip(ret, -0.9, 5))
        s20, s50, s200, e20 = roll_mean(c, 20), roll_mean(c, 50), roll_mean(c, 200), ema(c, 20)
        m1, m2 = roll_mean(lr, 252), roll_mean(lr * lr, 252)
        vol = np.sqrt(np.maximum(m2 - m1 * m1, 0)) * np.sqrt(252)
        v50 = shift(roll_mean(v, 50))
        hi252, hi60, hi50 = roll(np.max, h, 252), roll(np.max, h, 60), shift(roll(np.max, h, 50))
        off = c / hi252 - 1
        c21 = shift(c, 21)
        trend, choch, ob_lo, ob_hi = _structure(o, h, l, c)
        lo20 = shift(roll(np.min, l, 20))
        rng = lambda n: roll(np.max, h, n) - roll(np.min, l, n)
        mid75 = (roll(np.max, h, 75) + roll(np.min, l, 75)) / 2
        green = c > o
        # newest unfilled bullish gap of the last 20 days: today dips into it and holds above its floor
        fvg = np.zeros(len(c), bool)
        floor2, gap_up = shift(h, 2), l - shift(h, 2) > 0.2 * atr
        for k in range(1, 21):
            fvg |= (shift(gap_up.astype(float), k) == 1) & (l <= shift(l, k)) & (c > shift(floor2, k)) & green
        out = {
            "o": o, "h": h, "l": l, "c": c, "atr": atr / c, "vol": vol, "off_high": off,
            "turnover": roll(np.median, c * v, 60) if len(c) >= 60 else np.full(len(c), np.nan),
            "mom12": c21 / shift(c, 252) - 1, "mom6": c21 / shift(c, 126) - 1,
            "weird": recent(np.abs(ret) > 0.25, 252),  # demerger, bad tick, odd listing: its momentum is not real
            "breakout50": (c > hi50) & (v > 1.5 * v50),
            "vcp": (rng(10) < 0.5 * rng(50)) & (c > 0.9 * hi60) & (roll_mean(v, 10) < roll_mean(v, 50)) & (c > s50) & (s50 > s200),
            "pullback": (s50 > s200) & (c > s50) & (roll(np.min, l - e20, 3) <= 0) & (c > e20) & green,
            "supertrend": supertrend(h, l, c, roll_mean(tr, 10)),
            "above200": c > s200, "near_high": off > -0.10,
            "structure": trend > 0, "choch": recent(choch, 10),
            "ob_retest": recent((l <= ob_hi) & (l >= ob_lo * 0.98), 5) & (c > ob_hi) & (trend > 0),
            "fvg_retest": fvg,
            "sweep": recent((l < lo20) & (c > lo20), 3) & (c > lo20),
            "discount": c < mid75,
            "room": (hi60 - c >= 1.5 * STOP_ATR * atr) | (c >= 0.995 * hi252),
            "dip_turn": (off < -0.10) & (off > -0.35) & (c > shift(roll(np.max, h, 5))) & (c > s20),
            "volume_surge": (v > 2 * v50) & (c > pc) & green,
            "engulfing": green & (shift(c) < shift(o)) & (c > shift(o)) & (o <= shift(c)),
        }
    return out


BOOL = tuple(IDEAS.values()) + ("weird",)


def rank(x, ok):
    """Percentile 0..1 of every stock against the eligible ones, day by day."""
    out = np.full(x.shape, np.nan, np.float32)
    for t in range(x.shape[0]):
        i = np.flatnonzero(ok[t] & np.isfinite(x[t]))
        if len(i) > 1:
            out[t, i] = np.argsort(np.argsort(x[t, i])) / (len(i) - 1)
    return out


def market(daily, keep=None, min_turnover=2e7, min_price=10.0, last=None):
    """All stocks on one calendar. keep: only these features; last: only the newest n days."""
    days = sorted({r[0] for rows in daily.values() for r in rows[-(last or 10 ** 6):]})[-(last or 10 ** 6):]
    at = {d: i for i, d in enumerate(days)}
    syms, cols, T = [], {}, len(days)
    for s in sorted(daily):
        f = chart(daily[s])
        if f is None:
            continue
        src = np.array([j for j, r in enumerate(daily[s]) if r[0] in at], dtype=int)
        if not len(src):
            continue
        dst = np.array([at[daily[s][j][0]] for j in src])
        syms.append(s)
        for k, x in f.items():
            if keep and k not in keep:
                continue
            a = np.zeros(T, bool) if k in BOOL else np.full(T, np.nan, np.float32)
            a[dst] = x[src]
            cols.setdefault(k, []).append(a)
    M = {k: np.stack(v, axis=1) for k, v in cols.items()}
    M["days"], M["syms"] = days, syms
    ok = (M["turnover"] >= min_turnover) & (M["c"] >= min_price) & np.isfinite(M["mom12"]) & ~M["weird"]
    M["ok"] = ok
    with np.errstate(all="ignore"):  # NSE's own momentum recipe: 6 and 12 months, each divided by risk
        M["mom"] = rank((rank(M["mom12"] / M["vol"], ok) + rank(M["mom6"] / M["vol"], ok)) / 2, ok)
        M["calm"] = rank(-M["vol"], ok)
        M["size"] = rank(M["turnover"], ok)
    return M
