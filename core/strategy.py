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

from . import analysis
from . import candles, features, pa, smc
from .bars import resample
from .indicators import atr, ema, rsi, vwap

DEFAULT_PARAMS = {
    "setup": "orb",              # smart | orb | breakout (markets pick theirs in config)
    "min_score": 7,              # smart: confluence points needed (see core/analysis.score)
    "index_gate": True,          # never buy against a bearish index / short against a bullish one
    "triggers": ["orb", "pdh", "vwap", "cpr", "donchian"],
    "min_rvol_day": 1.0,
    "vix_spike_pct": 8.0,        # fear index up this much today -> half risk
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
    # quality filters + dynamic levels (off by default; India turns them on)
    "rsi_exhaust": 0,            # N > 0: no momentum buys above RSI 100-N, no momentum shorts below N (chasing)
    "require_trend_agree": False,  # momentum setups: EMA 9/21 AND Supertrend must both agree
    "structure_stop": False,     # stop beyond the last swing (+0.25 ATR), between stop_atr and max_stop_atr
    "max_stop_atr": 3.5,
    "liquidity_target": False,   # target no further than the next liquidity level, if that is >= min_target_r away
    "min_target_r": 1.3,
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


_EMA = {}


def _ema_last(symbol, combined, closes, n):
    """EMA's last value, cached per (symbol, last bar, length): the shadow tester asks
    for the same numbers for all 20 strategy variants."""
    k = (symbol, combined[-1].t, combined[-1].c, len(closes), n)
    v = _EMA.get(k)
    if v is None:
        if len(_EMA) > 20000:
            _EMA.clear()
        v = _EMA[k] = ema(closes, n)[-1]
    return v


def merged(params):
    p = dict(DEFAULT_PARAMS)
    p.update(params or {})
    return p


def _hour_local(t, tz):
    return t.astimezone(tz).hour


# the study judged raw setups: the older optional filters stay off inside the playbook
PLAYBOOK_BASE = {"require_trend_agree": False, "rsi_exhaust": 0, "liquidity_target": False, "index_gate": False,
                 "min_volume_x": 0, "require_structure": False, "require_candle": False, "skip_fake": False}

MOMENTUM = ("smart", "orb", "breakout", "vwap_trend", "ema_pullback", "inside_bar")


def find_signal(symbol, day_bars, history, p, open_dt, close_dt, tz, spread=0.0, ctx=None):
    """The raw setup, then the quality filters and dynamic stop / target. Setup "playbook"
    asks every setup the study approved and keeps the one with the most agreement."""
    if p["setup"] == "playbook":
        best = None
        for e in p.get("playbook") or []:
            q = dict(p, setup=e["setup"], confluence_k=e["k"], **PLAYBOOK_BASE)
            s = find_signal(symbol, day_bars, history, q, open_dt, close_dt, tz, spread, ctx)
            if s and (best is None or s["features"]["agree"] > best["features"]["agree"]):
                best = s
        return best
    sig = _raw_signal(symbol, day_bars, history, p, open_dt, close_dt, tz, spread, ctx)
    if not sig:
        return None
    sig = refine(sig, (history or [])[-300:] + day_bars, p, analysis.prev_day(history, tz))
    if sig and p.get("confluence"):
        f = features.describe(sig, day_bars, history, tz, open_dt, ctx)
        yes = [n for n, rule in p["confluence"] if features.passes(f, [rule])]
        if len(yes) < p.get("confluence_k", 1):
            return None
        sig["features"].update(agree=len(yes), agree_max=len(p["confluence"]), agree_why=yes)
    return sig


def refine(sig, combined, p, pday=(None, None, None)):
    """Drops exhausted / counter-trend momentum entries, then puts the stop behind
    real structure and the target at the next liquidity level. Reward is never
    stretched beyond the setup's own R multiple, and the stop never goes below
    the setup's own distance. All of it is off unless the market's config says so."""
    long = sig["side"] == "long"
    if p["setup"] in MOMENTUM:
        n = p.get("rsi_exhaust") or 0
        r = sig["features"].get("rsi")
        if n and r is not None and ((long and r > 100 - n) or (not long and r < n)):
            return None
        if p.get("require_trend_agree"):
            closes = [b.c for b in combined[-200:]]
            ef, es = _ema_last(sig["symbol"], combined, closes, p["ema_fast"]), \
                _ema_last(sig["symbol"], combined, closes, p["ema_slow"])
            st, _ = analysis.supertrend(combined[-120:], int(p.get("st_n", 10)), float(p.get("st_mult", 3.0)))
            if (long and (ef <= es or st < 0)) or (not long and (ef >= es or st > 0)):
                return None
    a, entry = sig["atr"], sig["entry"]
    if p.get("structure_stop"):
        sl = smc.structure_stop(combined, sig["side"], entry, a, abs(entry - sig["stop"]),
                                p.get("max_stop_atr", 3.5) * a)
        k = abs(entry - sl) / abs(entry - sig["stop"])
        if not sig["features"].get("revert_to"):
            sig["target"] = entry + (sig["target"] - entry) * k
        sig["stop"] = sl
        sig["features"]["stop_pct"] = round(abs(entry - sl) / entry * 100, 4)
    if p.get("liquidity_target"):
        dist = abs(entry - sig["stop"])
        lv = smc.next_liquidity(combined, sig["side"], entry, extra=[x for x in pday[:2] if x],
                                min_dist=p.get("min_target_r", 1.3) * dist)
        if lv is not None and abs(lv - entry) < abs(sig["target"] - entry):
            sig["target"] = lv
            sig["features"]["target_at"] = "next liquidity"
    return sig


def _raw_signal(symbol, day_bars, history, p, open_dt, close_dt, tz, spread=0.0, ctx=None):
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
    ef, es = _ema_last(symbol, combined, closes, p["ema_fast"]), _ema_last(symbol, combined, closes, p["ema_slow"])
    vw = vwap(day_bars)

    side = None
    feats = {}
    avg_v = 0.0
    if p["setup"] == "smart":
        res = _smart(symbol, day_bars, history, p, open_dt, tz, spread, ctx, a, bar_close, hour,
                     mins_from_open, combined)
        if res and p.get("require_structure"):
            st = pa.mtf_structure(combined)
            if not pa.structure_ok(res["side"], st):
                return None
            res["features"]["structure"] = "5m %s, 15m %s, 1h %s" % (st["5m"], st["15m"], st["1h"])
        if res and p.get("skip_fake", True) and pa.fake_breakout(last, res["side"]):
            return None
        return res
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
    elif p["setup"] in LAB_SETUPS:
        res = _lab_setup(p["setup"], day_bars, combined, p, vw, ef, es, a, mins_from_open, history)
        if not res:
            return None
        side, extra, avg_v = res
        feats.update(extra)
    else:
        raise ValueError("unknown setup %r" % p["setup"])
    if not side:
        return None
    idx = (ctx or {}).get("index")
    if idx and p.get("index_gate", True):
        bias = idx["bias"]
        if (ctx or {}).get("invert"):
            bias = {"bullish": "bearish", "bearish": "bullish"}.get(bias, bias)
        if (side == "long" and bias == "bearish") or (side == "short" and bias == "bullish"):
            return None

    # volume vs the SAME time of day on earlier sessions (the opening auction
    # bar no longer makes every later bar look quiet); fall back to the window average
    _, bar_r = analysis.rel_volume(day_bars, history, tz)
    vol_x = bar_r if bar_r is not None else ((last.v / avg_v) if avg_v > 0 else None)
    if vol_x is not None and vol_x < p["min_volume_x"]:
        return None

    if p.get("skip_fake", True) and p["setup"] not in REVERSAL \
            and pa.fake_breakout(last, side):
        return None  # breakout candle with a long rejection wick = fake move
    if p.get("require_structure"):
        st = pa.mtf_structure(combined)
        if not pa.structure_ok(side, st):
            return None
        feats["structure"] = "5m %s, 15m %s, 1h %s" % (st["5m"], st["15m"], st["1h"])
    if p.get("require_candle"):
        pat = candles.confirms(day_bars, side)
        if not pat:
            return None
        feats["candle"] = pat
    if not _event_ok(p, bar_close, tz):
        return None

    entry = last.c
    dist = max(p["stop_atr"] * a, entry * p.get("min_stop_pct", 0.0) / 100.0,
               spread * p.get("min_stop_spread_x", 0.0))
    if feats.get("stop_at") is not None:  # stop just beyond the swept wick
        sa = feats.pop("stop_at")
        if (side == "long" and sa < entry) or (side == "short" and sa > entry):
            dist = max(abs(entry - sa), spread * p.get("min_stop_spread_x", 0.0))
    if side == "long":
        stop, target = entry - dist, entry + p["target_r"] * dist
    else:
        stop, target = entry + dist, entry - p["target_r"] * dist
    if feats.get("revert_to"):  # mean reversion: the target is the mean (VWAP), not a fixed R
        tgt = feats["revert_to"]
        if abs(tgt - entry) < 0.8 * dist:
            return None
        target = tgt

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


def _smart(symbol, day_bars, history, p, open_dt, tz, spread, ctx, a, bar_close, hour, mins_from_open, combined):
    """Confluence setup: the last bar closes through a key level (opening range,
    yesterday's high/low, VWAP, CPR pivot or a Donchian high/low) AND enough of
    index bias, relative strength, EMA, Supertrend, MACD, VWAP, CPR, RSI and
    relative volume agree. Index against the trade = no trade."""
    f = analysis.facts(day_bars, history, tz, p, open_dt)
    prev_close = day_bars[-2].c
    n = p["breakout_lookback"]
    best = None
    for side in (("long", "short") if p["allow_short"] else ("long",)):
        hits = analysis.triggers(side, f, prev_close, p)
        if "donchian" in (p.get("triggers") or ["donchian"]) and len(combined) >= n + 2:
            w = combined[-(n + 1):-1]
            lv = max(b.h for b in w) if side == "long" else min(b.l for b in w)
            if (side == "long" and f["price"] > lv >= prev_close) or (side == "short" and f["price"] < lv <= prev_close):
                hits.append(("donchian", lv, "%d-bar %s" % (n, "high" if side == "long" else "low")))
        if not hits:
            continue
        pts, mx, pro, con, block = analysis.score(side, f, ctx, p)
        if block:
            continue
        need = p.get("min_score", 7) * mx / 11.0  # 11 = all checks available; fewer feeds, fewer points needed
        if pts < need:
            continue
        if f["rvol_bar"] is not None and f["rvol_bar"] < p.get("min_volume_x", 0) * 0.6:
            continue  # breakout on a dead bar
        if best is None or pts > best[1]:
            best = (side, pts, mx, pro, con, hits)
    if not best:
        return None
    side, pts, mx, pro, con, hits = best
    entry = f["price"]
    dist = max(p["stop_atr"] * a, entry * p.get("min_stop_pct", 0.0) / 100.0, spread * p.get("min_stop_spread_x", 0.0))
    if side == "long":
        stop, target = entry - dist, entry + p["target_r"] * dist
    else:
        stop, target = entry + dist, entry - p["target_r"] * dist
    idx = (ctx or {}).get("index") or {}
    feats = {
        "setup": "smart:" + hits[0][0],
        "trigger": ", ".join(h[2] for h in hits),
        "side": side,
        "hour": hour,
        "weekday": bar_close.astimezone(tz).weekday(),
        "mins_from_open": round(mins_from_open),
        "score": pts,
        "score_max": mx,
        "why": pro[:6],
        "against": con[:4],
        "index": idx.get("name"),
        "index_bias": idx.get("bias"),
        "vol_x": round(f["rvol_bar"], 3) if f["rvol_bar"] is not None else None,
        "rvol_day": round(f["rvol_day"], 3) if f["rvol_day"] is not None else None,
        "atr_pct": round(a / entry * 100, 4),
        "rsi": round(f["rsi"], 2),
        "chg_pct": round(f["chg_pct"], 3),
        "stop_pct": round(dist / entry * 100, 4),
        "dist_vwap_pct": round((entry - f["vwap"]) / f["vwap"] * 100, 4) if f["vwap"] else 0.0,
    }
    return {"symbol": symbol, "side": side, "entry": entry, "stop": stop, "target": target, "atr": a,
            "bar_time": bar_close.isoformat(), "features": feats}


# --- Strategy Lab setups (documented, well-known intraday systems) -----------
LAB_SETUPS = ("vwap_trend", "vwap_revert", "rsi2", "ema_pullback", "inside_bar", "engulf_level",
              "sweep_reversal", "gap_fill", "choch", "ob_retest", "fvg_retest", "liq_grab", "noise_band", "day_trend", "level_retest")
REVERSAL = ("sweep_reversal", "engulf_level", "vwap_revert", "rsi2", "gap_fill", "ob_retest", "fvg_retest", "liq_grab")


def _event_ok(p, bar_close, tz):
    """News/event filter: no new entries on listed high-impact days (RBI / FOMC /
    CPI / budget / results...) when skip_event_days is on."""
    if not p.get("skip_event_days"):
        return True
    return bar_close.astimezone(tz).date().isoformat() not in set(p.get("event_days") or [])


def _lab_setup(name, day, combined, p, vw, ef, es, a, mins_from_open, combined_hist=None):
    """Returns (side, features, avg_volume) or None.

    vwap_trend   - Zarattini & Aziz style: trade in the direction price crosses VWAP,
                   only with the EMA trend.
    vwap_revert  - price stretched beyond VWAP +/- k standard deviations, a reversal
                   candle, target back at VWAP.
    rsi2         - Larry Connors RSI(2): buy a sharp dip (RSI2 < 10) inside an uptrend
                   (price above the 200-bar EMA), mirror for shorts.
    ema_pullback - trend (EMA20 > EMA50) pulls back to EMA20 and closes back with a
                   bullish candle.
    inside_bar   - inside-bar breakout in the trend direction.
    engulf_level - engulfing / hammer candle at yesterday's high/low or VWAP.
    choch        - change of character: price closes through the last swing against the trend.
    ob_retest    - after a structure break, price comes back to the order block (last opposite
                   candle before the move) in the discount half and closes away from it.
    fvg_retest   - same, at the fair value gap the move left behind.
    liq_grab     - Raschke / Connors "Turtle Soup": yesterday's high/low, the opening range or equal
                   highs/lows are run, then the candle closes back inside.
    noise_band   - Zarattini, Barbon & Aziz (2024) intraday momentum: price leaves the band it
                   normally moves in by this time of day (checked every 30 minutes).
    level_retest - yesterday's high/low is broken by a 5-minute close, price comes back to test
                   it within an hour and closes away again, with the 15-minute chart agreeing.
    day_trend    - Gao, Han, Li & Zhou (2018) intraday momentum: at 2 PM IST join a day that has
                   already moved clearly one way.
    """
    last, prev = day[-1], day[-2]
    closes = [b.c for b in combined[-260:]]
    avg_v = sum(b.v for b in day) / len(day)
    up, down = ef > es, ef < es
    side, f = None, {}
    if name == "vwap_trend":
        if last.c > vw >= prev.c and up:
            side = "long"
        elif last.c < vw <= prev.c and down:
            side = "short"
    elif name == "vwap_revert":
        if len(day) < 6:
            return None
        tp = [(b.h + b.l + b.c) / 3 for b in day]
        vol = [max(b.v, 1) for b in day]
        tv = sum(vol)
        var = sum(v * (x - vw) ** 2 for x, v in zip(tp, vol)) / tv
        sd = var ** 0.5
        k = p.get("band_k", 2.0)
        if sd <= 0:
            return None
        if prev.l < vw - k * sd and last.c > last.o and last.c > prev.c:
            side = "long"
        elif prev.h > vw + k * sd and last.c < last.o and last.c < prev.c:
            side = "short"
        f["revert_to"] = vw
        f["band_sd_pct"] = round(sd / vw * 100, 4)
    elif name == "rsi2":
        if len(closes) < 200:
            return None
        r2 = rsi(closes, 2)
        trend = ema(closes, 200)[-1]
        lo, hi = p.get("rsi2_lo", 10), 100 - p.get("rsi2_lo", 10)
        if r2 < lo and last.c > trend:
            side = "long"
        elif r2 > hi and last.c < trend:
            side = "short"
        f["rsi2"] = round(r2, 1)
        f["revert_to"] = vw if ((side == "long" and vw > last.c) or (side == "short" and vw < last.c)) else None
        if not f["revert_to"]:
            f.pop("revert_to")
    elif name == "ema_pullback":
        e20 = ema(closes, 20)[-1]
        if up and last.l <= e20 * 1.0005 and last.c > e20 and last.c > last.o:
            side = "long"
        elif down and last.h >= e20 * 0.9995 and last.c < e20 and last.c < last.o:
            side = "short"
    elif name == "inside_bar":
        if len(day) < 3:
            return None
        mother, ib = day[-3], day[-2]
        if candles.inside(mother, ib):
            if last.c > ib.h and up:
                side = "long"
            elif last.c < ib.l and down:
                side = "short"
    elif name == "engulf_level":
        levels = [vw]
        hist = combined[:-len(day)]
        if hist:
            # yesterday = bars of the last earlier date
            d0 = hist[-1].t.date()
            yd = [b for b in hist[-120:] if b.t.date() == d0]
            if yd:
                levels += [max(b.h for b in yd), min(b.l for b in yd)]
        near = any(abs(last.l - lv) <= 0.5 * a or abs(last.h - lv) <= 0.5 * a for lv in levels)
        if near:
            if candles.bullish_engulfing(prev, last) or candles.hammer(last):
                side = "long"
            elif candles.bearish_engulfing(prev, last) or candles.shooting_star(last):
                side = "short"
    elif name == "sweep_reversal":
        r = pa.sweep_reversal(day, combined, a)
        if r:
            side = r[0]
            f["swept"] = round(r[1], 6)
            f["stop_at"] = r[2] - 0.2 * a if side == "long" else r[2] + 0.2 * a
            f["candle"] = "pin bar (liquidity sweep)"
    elif name == "gap_fill":
        hist = combined[:-len(day)]
        pc = hist[-1].c if hist else None
        n_or = max(1, p.get("or_minutes", 15) // p.get("interval_min", 5))
        r = pa.gap_fill(day, pc, day[:n_or], p.get("min_gap_pct", 0.4))
        if r:
            side = r[0]
            f["revert_to"] = r[1]
            f["gap_pct"] = round((day[0].o - pc) / pc * 100, 3)
    elif name in ("choch", "ob_retest", "fvg_retest"):
        ms = smc.market_structure(combined[-160:], 3)
        n = min(160, len(combined))
        if ms["events"]:
            e = ms["events"][-1]
            up_ = e["dir"] > 0
            if name == "choch":
                if e["i"] == n - 1 and e["kind"] == "choch":
                    side = "long" if up_ else "short"
            elif 2 <= n - 1 - e["i"] <= 30:
                zone = e["ob"]
                if name == "fvg_retest":
                    want = "bullish" if up_ else "bearish"
                    zone = next(((lo, hi) for k, lo, hi in smc.fair_value_gaps(combined[:-1], a, 40) if k == want), None)
                lo, hi = smc.dealing_range(combined, 40)
                mid = (lo + hi) / 2
                if zone and (last.l if up_ else last.h) * e["dir"] <= (zone[1] if up_ else zone[0]) * e["dir"] \
                        and (last.c - (zone[1] if up_ else zone[0])) * e["dir"] > 0 \
                        and (last.c - last.o) * e["dir"] > 0 and ((last.l if up_ else last.h) - mid) * e["dir"] <= 0:
                    side = "long" if up_ else "short"
                    f["stop_at"] = min(zone[0], last.l) - 0.2 * a if up_ else max(zone[1], last.h) + 0.2 * a
                    f["zone_at"] = [round(zone[0], 2), round(zone[1], 2)]
    elif name == "liq_grab":
        hist = combined[:-len(day)]
        d0 = hist[-1].t.date() if hist else None
        yd = [b for b in hist[-120:] if b.t.date() == d0]
        n_or = max(1, p.get("or_minutes", 15) // p.get("interval_min", 5))
        orb = day[:n_or] if len(day) > n_or else []
        rng = max(last.h - last.l, 1e-9)
        for d in (1, -1):
            lv = smc.equal_levels(combined[:-1], a, -d)
            for grp in (yd, orb):
                if grp:
                    lv.append(min(b.l for b in grp) if d > 0 else max(b.h for b in grp))
            ext = last.l if d > 0 else last.h
            hit = [x for x in lv if (x - ext) * d > 0 and (last.c - x) * d > 0 and (prev.c - x) * d > -0.2 * a]
            wick = (min(last.o, last.c) - last.l) if d > 0 else (last.h - max(last.o, last.c))
            if hit and wick >= 0.4 * rng and rng >= 0.6 * a:
                side = "long" if d > 0 else "short"
                f["swept"] = round(hit[0], 2)
                f["stop_at"] = ext - 0.2 * a * d
                break
    elif name == "noise_band":
        hist = (combined_hist or [])[-800:]
        if (mins_from_open % 30) or mins_from_open < 30:
            return None
        by = analysis._memo(analysis._ckey("nb", hist), lambda: list(_group_days(hist)))[-14:]
        i = len(day) - 1
        mv = [abs(x[i].c / x[0].o - 1) for x in by if len(x) > i]
        if len(mv) < 7:
            return None
        s = sum(mv) / len(mv)
        pc = hist[-1].c
        ub, lb = max(day[0].o, pc) * (1 + s), min(day[0].o, pc) * (1 - s)
        if last.c > ub and last.c > vw:
            side = "long"
        elif last.c < lb and last.c < vw:
            side = "short"
        f["band_pct"] = round(s * 100, 3)
    elif name == "level_retest":
        hist = combined[:-len(day)]
        yd = [b for b in hist[-120:] if b.t.date() == hist[-1].t.date()] if hist else []
        if len(day) < 4 or not yd or not a:
            return None
        for d, lv in ((1, max(b.h for b in yd)), (-1, min(b.l for b in yd))):
            past = day[-13:-1]
            broke = next((i for i in range(len(past) - 1, -1, -1) if (past[i].c - lv) * d > 0
                          and ((past[i - 1].c if i else past[i].o) - lv) * d <= 0), None)
            if broke is None or broke == len(past) - 1 or any((b.c - lv) * d < -0.3 * a for b in past[broke:]):
                continue
            ext = last.l if d > 0 else last.h
            if (ext - lv) * d <= 0.3 * a and (last.c - lv) * d > 0 and (last.c - last.o) * d > 0 \
                    and pa.structure(resample(combined[-300:], 15)) != ("down" if d > 0 else "up"):
                side = "long" if d > 0 else "short"
                f["level"] = round(lv, 2)
                f["stop_at"] = min(ext, lv) - 0.3 * a if d > 0 else max(ext, lv) + 0.3 * a
                break
    elif name == "day_trend":
        if not 280 <= mins_from_open <= 285:
            return None
        hist = combined[:-len(day)]
        if not hist:
            return None
        mv = last.c / hist[-1].c - 1
        if abs(mv) >= p.get("day_trend_min", 0.004) and (last.c - day[0].o) * mv > 0:
            side = "long" if mv > 0 else "short"
        f["day_move_pct"] = round(mv * 100, 3)
    if side == "short" and not p["allow_short"]:
        return None
    if not side:
        return None
    return side, f, avg_v


def _group_days(bars):
    """Lists of bars per calendar date, oldest first."""
    cur = []
    for b in bars:
        if cur and b.t.date() != cur[-1].t.date():
            yield cur
            cur = []
        cur.append(b)
    if cur:
        yield cur
