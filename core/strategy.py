"""Entry setups. Ported in spirit from day-trader-skill's trader-scanner and
trader-entry (opening-range breakout, close-above-level), generalised so the
same code runs on NSE, US stocks and forex, and extended with an optional short
side and a Donchian breakout for markets that have no opening bell.

Every signal is evaluated on the LAST COMPLETED bar only (a wick is never a
trigger, only a close), exactly like trader-entry. The same function is used
live and in the backtest, so a backtest is an honest replay of the live rules.
"""

from __future__ import annotations

import datetime as dt

from .indicators import atr, ema, rsi, vwap

DEFAULT_PARAMS = {
    "setup": "orb",              # orb | breakout
    "interval_min": 5,
    "or_minutes": 15,            # opening range length (orb)
    "breakout_lookback": 24,     # bars (breakout)
    "ema_fast": 9,
    "ema_slow": 21,
    "require_trend": True,       # breakout: ema_fast vs ema_slow must agree; orb: close vs VWAP
    "min_volume_x": 1.2,         # trigger bar volume vs average (ignored when the feed has no volume)
    "atr_n": 14,
    "min_atr_pct": 0.0,
    "max_atr_pct": 100.0,
    "stop_atr": 1.5,
    "min_stop_pct": 0.0,         # stop at least this far (% of price) ...
    "min_stop_spread_x": 0.0,    # ... and at least this many spreads away, so costs stay small vs risk
    "target_r": 2.0,
    "trail_atr": 0.0,            # 0 = no trailing stop
    "trail_start_r": 1.0,
    "max_hold_minutes": 240,
    "no_entries_first_min": 15,  # minutes after open
    "no_entries_last_min": 60,   # minutes before close
    "flatten_last_min": 10,      # close everything this many minutes before the close
    "allow_short": False,
    "blocked_symbols": [],
    "blocked_hours": [],         # local market hours (int) where new entries are skipped
    "min_mc_prob": 0.0,          # Time Machine gate: P(target before stop); 0 = off
    # risk + sizing
    "risk_per_trade_pct": 0.5,
    "max_position_pct": 20.0,
    "leverage": 1.0,
    "max_open_positions": 3,
    "max_trades_per_day": 6,
    "daily_loss_limit_pct": 2.0,
    "max_consecutive_losses": 3,
}


def merged(params):
    p = dict(DEFAULT_PARAMS)
    p.update(params or {})
    return p


def _hour_local(t, tz):
    return t.astimezone(tz).hour


def find_signal(symbol, day_bars, history, p, open_dt, close_dt, tz, spread=0.0):
    """day_bars: today's completed bars (oldest first). history: completed bars
    from earlier sessions. Returns a signal dict or None."""
    if len(day_bars) < 2:
        return None
    if symbol in (p.get("blocked_symbols") or []):
        return None
    step = dt.timedelta(minutes=p["interval_min"])
    last, prev = day_bars[-1], day_bars[-2]
    bar_close = last.t + step
    mins_from_open = (bar_close - open_dt).total_seconds() / 60
    mins_to_close = (close_dt - bar_close).total_seconds() / 60
    if mins_from_open < p["no_entries_first_min"] or mins_to_close < p["no_entries_last_min"]:
        return None
    hour = _hour_local(bar_close, tz)
    if hour in (p.get("blocked_hours") or []):
        return None

    combined = (history or [])[-300:] + day_bars
    a = atr(combined[-(p["atr_n"] + 1):], p["atr_n"])
    if a <= 0:
        return None
    atr_pct = a / last.c * 100
    if atr_pct < p["min_atr_pct"] or atr_pct > p["max_atr_pct"]:
        return None
    closes = [b.c for b in combined[-200:]]
    ef, es = ema(closes, p["ema_fast"])[-1], ema(closes, p["ema_slow"])[-1]
    vw = vwap(day_bars)

    side = None
    feats = {}
    if p["setup"] == "orb":
        or_end = open_dt + dt.timedelta(minutes=p["or_minutes"])
        or_bars = [b for b in day_bars if b.t < or_end]
        if len(or_bars) < max(1, p["or_minutes"] // p["interval_min"]) or len(day_bars) <= len(or_bars):
            return None
        orh, orl = max(b.h for b in or_bars), min(b.l for b in or_bars)
        avg_v = sum(b.v for b in or_bars) / len(or_bars)
        if last.c > orh and prev.c <= orh:
            side = "long"
        elif p["allow_short"] and last.c < orl and prev.c >= orl:
            side = "short"
        if side and p["require_trend"]:
            if (side == "long" and last.c < vw) or (side == "short" and last.c > vw):
                side = None
        feats["or_range_pct"] = round((orh - orl) / last.c * 100, 4)
    elif p["setup"] == "breakout":
        n = p["breakout_lookback"]
        if len(combined) < n + 2:
            return None
        window = combined[-(n + 1):-1]
        hi, lo = max(b.h for b in window), min(b.l for b in window)
        avg_v = sum(b.v for b in window) / len(window)
        if last.c > hi and prev.c <= hi:
            side = "long"
        elif p["allow_short"] and last.c < lo and prev.c >= lo:
            side = "short"
        if side and p["require_trend"]:
            if (side == "long" and ef < es) or (side == "short" and ef > es):
                side = None
        feats["range_pct"] = round((hi - lo) / last.c * 100, 4)
    else:
        raise ValueError("unknown setup %r" % p["setup"])
    if not side:
        return None

    vol_x = (last.v / avg_v) if avg_v > 0 else None
    if vol_x is not None and vol_x < p["min_volume_x"]:
        return None

    entry = last.c
    dist = max(p["stop_atr"] * a, entry * p.get("min_stop_pct", 0.0) / 100.0,
               spread * p.get("min_stop_spread_x", 0.0))
    if side == "long":
        stop, target = entry - dist, entry + p["target_r"] * dist
    else:
        stop, target = entry + dist, entry - p["target_r"] * dist

    prev_close = history[-1].c if history else day_bars[0].o
    feats.update({
        "setup": p["setup"],
        "side": side,
        "hour": hour,
        "weekday": bar_close.astimezone(tz).weekday(),
        "mins_from_open": round(mins_from_open),
        "vol_x": round(vol_x, 3) if vol_x is not None else None,
        "atr_pct": round(atr_pct, 4),
        "gap_pct": round((day_bars[0].o - prev_close) / prev_close * 100, 4) if prev_close else 0.0,
        "rsi": round(rsi(closes), 2),
        "ema_trend": round((ef / es - 1) * 100, 4) if es else 0.0,
        "stop_pct": round(dist / entry * 100, 4),
        "dist_vwap_pct": round((last.c - vw) / vw * 100, 4) if vw else 0.0,
    })
    return {
        "symbol": symbol,
        "side": side,
        "entry": entry,
        "stop": stop,
        "target": target,
        "atr": a,
        "bar_time": bar_close.isoformat(),
        "features": feats,
    }
