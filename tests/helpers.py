import datetime as dt
import random
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.bars import Bar  # noqa: E402
from core.market import Market  # noqa: E402

UTC = dt.timezone.utc


class FakeMarket(Market):
    name = "fake"
    currency = "USD"
    tz = UTC

    def __init__(self, bars=None, params=None, symbols=("AAA",)):
        super().__init__({"symbols": list(symbols), "params": params or {}, "capital": 100000})
        self.bars = bars or {}

    def session(self, now):
        d = now.astimezone(UTC).date()
        if d.weekday() >= 5:
            return None
        return (dt.datetime.combine(d, dt.time(14, 30), tzinfo=UTC), dt.datetime.combine(d, dt.time(21, 0), tzinfo=UTC))

    def fetch_bars(self, symbols, now, days=5):
        return {s: self.bars.get(s, []) for s in symbols}


def day_bars(day, base=100.0, breakout_at=6, seed=1, trend=0.0, n=78):
    """Synthetic 5m session starting 14:30 UTC: flat opening range, then a
    high-volume breakout bar at index `breakout_at`, then drift by `trend`."""
    rng = random.Random(seed)
    out = []
    px = base
    t0 = dt.datetime.combine(day, dt.time(14, 30), tzinfo=UTC)
    for i in range(n):
        o = px
        if i < 3:
            c = base + rng.uniform(-0.3, 0.3)
            h, l, v = max(o, c) + 0.2, min(o, c) - 0.2, 1000
        elif i == breakout_at:
            c = base + 1.5
            h, l, v = c + 0.1, o - 0.1, 3000
        elif i < breakout_at:
            c = base + rng.uniform(-0.2, 0.2)
            h, l, v = max(o, c) + 0.1, min(o, c) - 0.1, 800
        else:
            c = o + trend + rng.uniform(-0.15, 0.15)
            h, l, v = max(o, c) + 0.1, min(o, c) - 0.1, 900
        out.append(Bar(t0 + dt.timedelta(minutes=5 * i), o, h, l, c, v))
        px = c
    return out


def history(days, **kw):
    bars = []
    kw.setdefault("breakout_at", 999)  # quiet earlier days, so relative volume is measured vs normal days
    for i, d in enumerate(days):
        bars += day_bars(d, seed=i + 10, **kw)
    return bars
