"""Price action, the way a discretionary trader reads a chart.

* market structure: swing highs/lows -> "up" (higher highs + higher lows),
  "down" (lower highs + lower lows) or "range", on 5-min, 15-min and 1-hour;
* fake move: a breakout candle that leaves a long wick back inside (stops were
  taken, price rejected) -> not a real breakout;
* liquidity sweep reversal (pin bar): price runs the recent swing low/high
  (where stops sit), then closes back inside with a long wick;
* gap fill: a gap open that fails to extend after the first 15 minutes tends to
  drift back toward yesterday's close.
Every one of these is tested by the Strategy Lab before it can trade.
"""

from __future__ import annotations

from .bars import resample


def swings(bars, k=2):
    """Confirmed swing highs/lows: (index, price) lists. A swing needs k bars each side."""
    hi, lo = [], []
    for i in range(k, len(bars) - k):
        w = bars[i - k:i + k + 1]
        if bars[i].h == max(b.h for b in w):
            hi.append((i, bars[i].h))
        if bars[i].l == min(b.l for b in w):
            lo.append((i, bars[i].l))
    return hi, lo


def structure(bars, k=2):
    hi, lo = swings(bars[-80:], k)
    if len(hi) < 2 or len(lo) < 2:
        return "range"
    hh, hl = hi[-1][1] > hi[-2][1], lo[-1][1] > lo[-2][1]
    lh, ll = hi[-1][1] < hi[-2][1], lo[-1][1] < lo[-2][1]
    if hh and hl:
        return "up"
    if lh and ll:
        return "down"
    return "range"


def mtf_structure(combined):
    """{"5m": .., "15m": .., "1h": ..} from 5-minute bars."""
    return {"5m": structure(combined[-80:]),
            "15m": structure(resample(combined[-300:], 15)),
            "1h": structure(resample(combined[-800:], 60), k=1)}


def structure_ok(side, st):
    """Long needs no DOWN structure on 15m/1h and 5m not down; mirror for shorts."""
    bad = "down" if side == "long" else "up"
    return st["15m"] != bad and st["1h"] != bad and st["5m"] != bad


def fake_breakout(bar, side):
    """Closed through the level but with a long wick back: >= 50% of the range is
    wick against the trade -> treat the breakout as fake."""
    rng = bar.h - bar.l
    if rng <= 0:
        return False
    wick = (bar.h - max(bar.o, bar.c)) if side == "long" else (min(bar.o, bar.c) - bar.l)
    return wick >= 0.5 * rng


def sweep_reversal(day, combined, a, lookback=12):
    """Pin bar that sweeps the recent swing low (high) and closes back inside.
    Returns (side, swept_level, wick_extreme) or None."""
    if len(combined) < lookback + 2:
        return None
    b = combined[-1]
    prior = combined[-(lookback + 1):-1]
    rng = b.h - b.l
    if rng <= 0 or rng < 0.6 * a:
        return None
    lo, hi = min(x.l for x in prior), max(x.h for x in prior)
    lower, upper = min(b.o, b.c) - b.l, b.h - max(b.o, b.c)
    if b.l < lo < b.c and lower >= 0.5 * rng and b.c >= b.o - 0.1 * rng:
        return "long", lo, b.l
    if b.h > hi > b.c and upper >= 0.5 * rng and b.c <= b.o + 0.1 * rng:
        return "short", hi, b.h
    return None


def gap_fill(day, prev_close, or_bars, min_gap_pct=0.4):
    """Gap that fails: after the opening range, price closes back through the
    opening range toward yesterday's close. Returns (side, target) or None."""
    if not day or not prev_close or len(or_bars) < 2 or len(day) <= len(or_bars):
        return None
    gap = (day[0].o - prev_close) / prev_close * 100
    if abs(gap) < min_gap_pct:
        return None
    orh, orl = max(b.h for b in or_bars), min(b.l for b in or_bars)
    last, prev = day[-1], day[-2]
    if gap > 0 and last.c < orl <= prev.c and last.c > prev_close:
        return "short", prev_close
    if gap < 0 and last.c > orh >= prev.c and last.c < prev_close:
        return "long", prev_close
    return None
