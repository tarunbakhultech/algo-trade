"""Candlestick patterns on 5-minute bars (classic definitions, kept strict).

Used two ways: as the trigger of some lab setups (engulfing / pin bar at a
level) and as an optional confirmation filter (require_candle) on any setup.
The Strategy Lab decides with walk-forward tests whether a pattern helps;
nothing here is assumed to work.
"""

from __future__ import annotations


def _body(b):
    return abs(b.c - b.o)


def _rng(b):
    return max(b.h - b.l, 1e-12)


def bullish_engulfing(prev, b):
    return prev.c < prev.o and b.c > b.o and b.c >= prev.o and b.o <= prev.c and _body(b) > _body(prev)


def bearish_engulfing(prev, b):
    return prev.c > prev.o and b.c < b.o and b.c <= prev.o and b.o >= prev.c and _body(b) > _body(prev)


def hammer(b):
    """Long lower wick (>= 2x body, >= 55% of range), close in the top third."""
    lower = min(b.o, b.c) - b.l
    return lower >= 2 * _body(b) and lower >= 0.55 * _rng(b) and (b.c - b.l) >= 0.66 * _rng(b)


def shooting_star(b):
    upper = b.h - max(b.o, b.c)
    return upper >= 2 * _body(b) and upper >= 0.55 * _rng(b) and (b.h - b.c) >= 0.66 * _rng(b)


def inside(prev, b):
    return b.h <= prev.h and b.l >= prev.l


def strong_close(b, side):
    """Marubozu-like: body >= 60% of range, closing in the trade direction."""
    if _body(b) < 0.6 * _rng(b):
        return False
    return b.c > b.o if side == "long" else b.c < b.o


def confirms(bars, side):
    """Name of the pattern on the last bar that agrees with `side`, or None."""
    if len(bars) < 2:
        return None
    prev, b = bars[-2], bars[-1]
    if side == "long":
        if bullish_engulfing(prev, b):
            return "bullish engulfing"
        if hammer(b):
            return "hammer"
    else:
        if bearish_engulfing(prev, b):
            return "bearish engulfing"
        if shooting_star(b):
            return "shooting star"
    if strong_close(b, side):
        return "strong close"
    return None
