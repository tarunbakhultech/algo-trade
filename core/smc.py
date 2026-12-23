"""Smart-money style levels as plain rules: where stops (liquidity) sit, sweeps,
break of structure, fair value gaps and order blocks. Feeds the dynamic stop /
target (core/strategy.refine) and the compact snapshot the Claude brain reads.
"""

from __future__ import annotations

from .pa import swings


def structure_stop(bars, side, entry, a, min_dist, max_dist):
    """Stop price just beyond the most recent confirmed swing that is at least
    min_dist away; never closer than min_dist, never further than max_dist."""
    hi, lo = swings(bars[-60:], 2)
    max_dist = max(min_dist, max_dist)
    dist = min_dist
    for _, px in reversed(lo if side == "long" else hi):
        d = (entry - px if side == "long" else px - entry) + 0.25 * a
        if d >= min_dist:
            dist = min(d, max_dist) if d <= max_dist else min_dist
            break
    return entry - dist if side == "long" else entry + dist


def next_liquidity(bars, side, entry, extra=(), min_dist=0.0):
    """Nearest swing high (long) / low (short) or extra level at least min_dist away."""
    hi, lo = swings(bars[-150:], 2)
    lv = [p for _, p in (hi if side == "long" else lo)] + list(extra)
    if side == "long":
        lv = [x for x in lv if x >= entry + min_dist]
        return min(lv) if lv else None
    lv = [x for x in lv if x <= entry - min_dist]
    return max(lv) if lv else None


def fair_value_gaps(bars, a, n=60):
    """Unfilled 3-candle gaps bigger than 0.2 ATR, newest first: (kind, low, high)."""
    b = bars[-n:]
    out = []
    for i in range(2, len(b)):
        later = b[i + 1:]
        if b[i].l - b[i - 2].h > 0.2 * a and all(x.l > b[i - 2].h for x in later):
            out.append(("bullish", b[i - 2].h, b[i].l))
        elif b[i - 2].l - b[i].h > 0.2 * a and all(x.h < b[i - 2].l for x in later):
            out.append(("bearish", b[i].h, b[i - 2].l))
    return out[::-1]


def order_block(bars, a, n=60):
    """Last opposite candle before the latest strong move (>= 1.5 ATR in 3 bars):
    (kind, low, high) or None."""
    b = bars[-n:]
    for i in range(len(b) - 1, 3, -1):
        move = b[i].c - b[i - 3].c
        if abs(move) < 1.5 * a:
            continue
        up = move > 0
        for j in range(i - 2, max(-1, i - 7), -1):
            if (b[j].c < b[j].o) == up and b[j].c != b[j].o:
                return ("bullish" if up else "bearish", b[j].l, b[j].h)
    return None


def last_sweep(bars, n=24, lookback=12):
    """Most recent bar (within n) that ran a prior extreme and closed back inside."""
    for i in range(len(bars) - 1, max(lookback, len(bars) - n) - 1, -1):
        w, b = bars[i - lookback:i], bars[i]
        lo, hi = min(x.l for x in w), max(x.h for x in w)
        if b.l < lo < b.c:
            return {"side": "sell-side swept (bullish)", "level": round(lo, 2), "bars_ago": len(bars) - 1 - i}
        if b.h > hi > b.c:
            return {"side": "buy-side swept (bearish)", "level": round(hi, 2), "bars_ago": len(bars) - 1 - i}
    return None


def read(bars, a):
    """Compact SMC summary of a 5-minute chart."""
    if len(bars) < 30 or a <= 0:
        return {}
    px = bars[-1].c
    hi, lo = swings(bars[-150:], 2)
    above = sorted({round(p, 2) for _, p in hi if p > px})[:3]
    below = sorted({round(p, 2) for _, p in lo if p < px}, reverse=True)[:3]
    bos = None
    if hi and px > hi[-1][1]:
        bos = "up (above last swing high)"
    elif lo and px < lo[-1][1]:
        bos = "down (below last swing low)"
    r2 = lambda t: t and [t[0], round(t[1], 2), round(t[2], 2)]
    return {"liquidity_above": above, "liquidity_below": below, "bos": bos, "sweep": last_sweep(bars),
            "fvg": [r2(g) for g in fair_value_gaps(bars, a)[:2]], "order_block": r2(order_block(bars, a))}
