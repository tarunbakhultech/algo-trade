"""Bars and small helpers shared by every market. Standard library only."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, asdict

UTC = dt.timezone.utc


@dataclass
class Bar:
    t: dt.datetime  # bar START time, timezone-aware
    o: float
    h: float
    l: float
    c: float
    v: float = 0.0

    def to_dict(self):
        d = asdict(self)
        d["t"] = self.t.isoformat()
        return d

    @staticmethod
    def from_dict(d):
        return Bar(parse_ts(d["t"]), float(d["o"]), float(d["h"]), float(d["l"]), float(d["c"]), float(d.get("v") or 0))


def parse_ts(s) -> dt.datetime:
    if isinstance(s, dt.datetime):
        return s if s.tzinfo else s.replace(tzinfo=UTC)
    if isinstance(s, (int, float)):
        return dt.datetime.fromtimestamp(s, tz=UTC)
    s = str(s).replace("Z", "+00:00")
    t = dt.datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def completed(bars, now, interval_min):
    """Only bars that have fully closed by `now`."""
    step = dt.timedelta(minutes=interval_min)
    return [b for b in bars if b.t + step <= now]


def sort_dedupe(bars):
    seen = {}
    for b in bars:
        seen[b.t] = b
    return [seen[k] for k in sorted(seen)]


def resample(bars, minutes):
    """Aggregate bars into `minutes` buckets aligned to the epoch."""
    out = []
    cur = None
    for b in bars:
        ts = int(b.t.timestamp())
        start = ts - ts % (minutes * 60)
        st = dt.datetime.fromtimestamp(start, tz=b.t.tzinfo or UTC)
        if cur is None or cur.t != st:
            if cur:
                out.append(cur)
            cur = Bar(st, b.o, b.h, b.l, b.c, b.v)
        else:
            cur.h = max(cur.h, b.h)
            cur.l = min(cur.l, b.l)
            cur.c = b.c
            cur.v += b.v
    if cur:
        out.append(cur)
    return out
