"""Time Machine (ported idea from day-trader-skill's trader-timemachine):
before taking a trade, replay the rest of the session many times by
bootstrapping the instrument's own recent bar returns, and report the odds
that the target is hit before the stop. Deterministic seed so runs repeat."""

from __future__ import annotations

import random


def p_target_first(history_bars, side, entry, stop, target, steps, paths=1000, seed=7):
    """Returns dict(p_target, p_stop, p_neither) or None if not enough data.
    Each simulated bar draws a real (open->high, open->low, open->close)
    triple from history, so intrabar wicks are modelled, with the stop
    assumed first when both are touched (same rule as the live exits)."""
    triples = []
    for b in history_bars[-500:]:
        if b.o > 0:
            triples.append((b.h / b.o - 1, b.l / b.o - 1, b.c / b.o - 1))
    if len(triples) < 30 or steps <= 0:
        return None
    rng = random.Random(seed)
    hit_t = hit_s = 0
    long = side == "long"
    for _ in range(paths):
        px = entry
        for _s in range(steps):
            hi, lo, cl = triples[rng.randrange(len(triples))]
            h, l = px * (1 + hi), px * (1 + lo)
            if long:
                if l <= stop:
                    hit_s += 1
                    break
                if h >= target:
                    hit_t += 1
                    break
            else:
                if h >= stop:
                    hit_s += 1
                    break
                if l <= target:
                    hit_t += 1
                    break
            px = px * (1 + cl)
    return {
        "p_target": round(hit_t / paths, 4),
        "p_stop": round(hit_s / paths, 4),
        "p_neither": round((paths - hit_t - hit_s) / paths, 4),
    }
