"""Indicators on lists of Bar. Standard library only."""

from __future__ import annotations


def ema(values, n):
    if not values:
        return []
    k = 2.0 / (n + 1)
    out = [values[0]]
    for x in values[1:]:
        out.append(out[-1] + k * (x - out[-1]))
    return out


def atr(bars, n=14):
    """Average true range of the last n bars (simple mean)."""
    if len(bars) < 2:
        return (bars[0].h - bars[0].l) if bars else 0.0
    trs = []
    for prev, b in zip(bars, bars[1:]):
        trs.append(max(b.h - b.l, abs(b.h - prev.c), abs(b.l - prev.c)))
    trs = trs[-n:]
    return sum(trs) / len(trs)


def rsi(closes, n=14):
    if len(closes) <= n:
        return 50.0
    gains = losses = 0.0
    for a, b in zip(closes[-n - 1:], closes[-n:]):
        d = b - a
        if d > 0:
            gains += d
        else:
            losses -= d
    if losses == 0:
        return 100.0
    rs = gains / losses
    return 100 - 100 / (1 + rs)


def vwap(bars):
    """Volume-weighted average price; an index has no volume, so there every bar counts the same."""
    if bars and not any(b.v for b in bars):
        return sum((b.h + b.l + b.c) / 3 for b in bars) / len(bars)
    pv = vol = 0.0
    for b in bars:
        tp = (b.h + b.l + b.c) / 3
        pv += tp * b.v
        vol += b.v
    return pv / vol if vol else (bars[-1].c if bars else 0.0)
