"""Chart analysis: index context, technical levels and the confluence score.

Everything a discretionary intraday trader looks at before taking a trade,
written as plain rules so the live bot and the backtest use the same logic:

* Index context: NIFTY / BANKNIFTY / SENSEX (India), SPY / QQQ (US), DXY
  (forex). Each index gets a bias (bullish / bearish / neutral) from its
  change vs yesterday, position vs today's open, EMA 9/21, Supertrend, MACD
  and the CPR pivot. A stock is only bought when its index is not bearish
  and only shorted when its index is not bullish.
* Volatility index (India VIX, ^VIX): a sharp rise only REDUCES risk.
* Per symbol: VWAP, EMA 9/21, Supertrend(10,3), MACD histogram, RSI,
  previous day high/low/close, CPR pivots, relative strength vs its index,
  relative volume vs the same time of day on earlier sessions.

Nothing here predicts the future. It just makes the bot wait for the trades
where many independent things agree, and skip the rest.
"""

from __future__ import annotations

import datetime as dt

from .indicators import atr, ema, rsi, vwap

_cache = {}


def _ckey(name, bars, *extra):
    if not bars:
        return None
    # value-based (ids get reused once a list is freed)
    return (name, len(bars), bars[0].t, bars[0].c, bars[-1].t, bars[-1].c, bars[len(bars) // 2].c) + extra


def _memo(key, fn):
    if key is None:
        return fn()
    if key not in _cache:
        if len(_cache) > 20000:
            _cache.clear()
        _cache[key] = fn()
    return _cache[key]


# --- indicators ----------------------------------------------------------
def supertrend(bars, n=10, mult=3.0):
    """(direction, line): direction +1 = up trend, -1 = down trend."""
    if len(bars) < n + 2:
        return 0, None
    trs = []
    up_band = dn_band = None
    direction = 1
    line = None
    for i in range(1, len(bars)):
        b, pv = bars[i], bars[i - 1]
        trs.append(max(b.h - b.l, abs(b.h - pv.c), abs(b.l - pv.c)))
        if len(trs) < n:
            continue
        a = sum(trs[-n:]) / n
        mid = (b.h + b.l) / 2
        bu, bl = mid + mult * a, mid - mult * a
        up_band = bu if up_band is None or bu < up_band or pv.c > up_band else up_band
        dn_band = bl if dn_band is None or bl > dn_band or pv.c < dn_band else dn_band
        if direction == 1 and b.c < dn_band:
            direction = -1
        elif direction == -1 and b.c > up_band:
            direction = 1
        line = dn_band if direction == 1 else up_band
    return direction, line


def macd_hist(closes, fast=12, slow=26, sig=9):
    if len(closes) < slow + sig:
        return 0.0
    f, s = ema(closes, fast), ema(closes, slow)
    m = [a - b for a, b in zip(f, s)]
    return m[-1] - ema(m, sig)[-1]


def _by_day(bars, tz):
    out = {}
    for b in bars:
        out.setdefault(b.t.astimezone(tz).date(), []).append(b)
    return out


def prev_day(history, tz):
    """(high, low, close) of the last session in history, or (None, None, None)."""
    def calc():
        if not history:
            return None, None, None
        last = history[-1].t.astimezone(tz).date()
        day = [b for b in history[-400:] if b.t.astimezone(tz).date() == last]
        return max(b.h for b in day), min(b.l for b in day), day[-1].c
    return _memo(_ckey("pd", history), calc)


def cpr(h, l, c):
    if h is None:
        return None
    p = (h + l + c) / 3
    bc = (h + l) / 2
    tc = 2 * p - bc
    return {"pivot": p, "tc": max(tc, bc), "bc": min(tc, bc), "r1": 2 * p - l, "s1": 2 * p - h}


def _slot_profile(history, tz, days):
    """{slot_time: [cumulative volume at that slot for each earlier day]} and per-slot bar volume."""
    def calc():
        cum, bar = {}, {}
        for d, bl in sorted(_by_day(history[-(days * 400):], tz).items())[-days:]:
            run = 0.0
            for b in bl:
                run += b.v
                s = b.t.astimezone(tz).time()
                cum.setdefault(s, []).append(run)
                bar.setdefault(s, []).append(b.v)
        return cum, bar
    return _memo(_ckey("slots", history, days), calc)


def rel_volume(day_bars, history, tz, days=10):
    """(day_rvol, bar_rvol) vs the same time of day on up to `days` earlier
    sessions. None when the feed has no volume (indices, forex)."""
    if not day_bars or not history or day_bars[-1].v <= 0:
        return None, None
    cum, bar = _slot_profile(history, tz, days)
    s = day_bars[-1].t.astimezone(tz).time()
    c, b = [x for x in cum.get(s, []) if x > 0], [x for x in bar.get(s, []) if x > 0]
    day_r = (sum(x.v for x in day_bars) / (sum(c) / len(c))) if len(c) >= 3 else None
    bar_r = (day_bars[-1].v / (sum(b) / len(b))) if len(b) >= 3 else None
    return day_r, bar_r


# --- facts about one chart -------------------------------------------------
def facts(day_bars, history, tz, p=None, open_dt=None):
    """Everything the score needs, from today's and earlier completed bars."""
    p = p or {}
    last = day_bars[-1]
    combined = (history or [])[-250:] + day_bars
    closes = [b.c for b in combined]
    ph, pl, pc = prev_day(history, tz)
    lv = cpr(ph, pl, pc)
    has_vol = sum(b.v for b in day_bars) > 0
    vw = vwap(day_bars) if has_vol else None
    st_dir, st_line = supertrend(combined[-120:], int(p.get("st_n", 10)), float(p.get("st_mult", 3.0)))
    day_r, bar_r = rel_volume(day_bars, history, tz) if has_vol else (None, None)
    f = {
        "price": last.c,
        "open": day_bars[0].o,
        "ema_f": ema(closes[-200:], p.get("ema_fast", 9))[-1],
        "ema_s": ema(closes[-200:], p.get("ema_slow", 21))[-1],
        "vwap": vw,
        "st_dir": st_dir,
        "st_line": st_line,
        "macd": macd_hist(closes[-200:]),
        "rsi": rsi(closes),
        "pdh": ph, "pdl": pl, "pdc": pc,
        "cpr": lv,
        "chg_pct": (last.c / pc - 1) * 100 if pc else 0.0,
        "rvol_day": day_r,
        "rvol_bar": bar_r,
        "atr": atr(combined[-(p.get("atr_n", 14) + 1):], p.get("atr_n", 14)),
        "day_high": max(b.h for b in day_bars),
        "day_low": min(b.l for b in day_bars),
    }
    if open_dt is not None:
        or_end = open_dt + dt.timedelta(minutes=p.get("or_minutes", 15))
        orb = [b for b in day_bars if b.t < or_end]
        if orb:
            f["orh"], f["orl"] = max(b.h for b in orb), min(b.l for b in orb)
    return f


def index_read(day_bars, history, tz, name=""):
    """Bias of an index (or DXY): bullish / bearish / neutral with reasons."""
    if not day_bars:
        return None
    f = facts(day_bars, history, tz)
    score, why = 0, []

    def vote(up, down, up_txt, dn_txt):
        nonlocal score
        if up:
            score += 1
            why.append(up_txt)
        elif down:
            score -= 1
            why.append(dn_txt)

    chg = f["chg_pct"]
    vote(chg > 0.1, chg < -0.1, "up %.2f%% vs yesterday" % chg, "down %.2f%% vs yesterday" % chg)
    vote(f["price"] > f["open"], f["price"] < f["open"], "above today's open", "below today's open")
    vote(f["ema_f"] > f["ema_s"], f["ema_f"] < f["ema_s"], "EMA 9 above 21", "EMA 9 below 21")
    vote(f["st_dir"] > 0, f["st_dir"] < 0, "Supertrend up", "Supertrend down")
    vote(f["macd"] > 0, f["macd"] < 0, "MACD rising", "MACD falling")
    if f["cpr"]:
        vote(f["price"] > f["cpr"]["tc"], f["price"] < f["cpr"]["bc"], "above CPR pivot", "below CPR pivot")
    if f["vwap"]:
        vote(f["price"] > f["vwap"], f["price"] < f["vwap"], "above VWAP", "below VWAP")
    bias = "bullish" if score >= 2 else "bearish" if score <= -2 else "neutral"
    return {"name": name, "bias": bias, "score": score, "chg_pct": round(chg, 3), "price": round(f["price"], 4),
            "reasons": why, "pdh": f["pdh"], "pdl": f["pdl"],
            "pivot": round(f["cpr"]["pivot"], 4) if f["cpr"] else None}


# --- context plumbing (shared by engine, backtest and plan) -------------------
def ctx_split(bars, open_dt, close_dt, regular=lambda b: True):
    """{name: (today, history)} for the context bars (keys starting with '@')."""
    out = {}
    for k, bl in bars.items():
        if k.startswith("@"):
            out[k[1:]] = ([b for b in bl if open_dt <= b.t < close_dt],
                          [b for b in bl if b.t < open_dt and regular(b)][-800:])
    return out


def reads_at(split, t, tz):
    """Index reads using only context bars that started at or before t."""
    out = {}
    for name, (today, hist) in split.items():
        upto = [b for b in today if b.t <= t]
        r = index_read(upto, hist, tz, name) if upto else None
        if r:
            out[name] = r
    return out


def ctx_for(spec, sym, reads):
    """The index read that matters for this symbol (+ whether it moves inversely)."""
    if not reads:
        return None
    name = (spec.get("map") or {}).get(sym) or spec.get("default")
    if name not in reads:
        name = next((n for n in reads if n != "VIX"), None)
    if not name:
        return None
    return {"index": reads[name], "invert": sym in (spec.get("invert") or []), "vix": reads.get("VIX")}


def vix_mult(reads, p):
    v = (reads or {}).get("VIX")
    lim = p.get("vix_spike_pct", 8.0)
    if v and lim and v["chg_pct"] >= lim:
        return 0.5, "fear index up %.1f%% today: half risk" % v["chg_pct"]
    return 1.0, None


# --- the score -----------------------------------------------------------
def score(side, f, ctx=None, p=None):
    """(points, max_points, reasons_for, reasons_against, block_reason)."""
    p = p or {}
    up = side == "long"
    pts, mx, pro, con = 0, 0, [], []

    def check(ok, txt_ok, txt_bad, weight=1):
        nonlocal pts, mx
        mx += weight
        if ok:
            pts += weight
            pro.append(txt_ok)
        else:
            con.append(txt_bad)

    block = None
    idx = (ctx or {}).get("index")
    if idx:
        bias = idx["bias"]
        if (ctx or {}).get("invert"):
            bias = {"bullish": "bearish", "bearish": "bullish"}.get(bias, bias)
        good, bad = ("bullish", "bearish") if up else ("bearish", "bullish")
        if bias == bad and p.get("index_gate", True):
            block = "%s is %s" % (idx["name"], idx["bias"])
        check(bias == good, "%s %s" % (idx["name"], idx["bias"]), "%s %s" % (idx["name"], idx["bias"]), 2)
        ichg = -idx["chg_pct"] if (ctx or {}).get("invert") else idx["chg_pct"]
        rs = f["chg_pct"] - ichg
        check(rs > 0 if up else rs < 0, "%s than %s (%+.2f%%)" % ("stronger" if up else "weaker", idx["name"], rs),
              "%s than %s (%+.2f%%)" % ("weaker" if up else "stronger", idx["name"], rs))
    check(f["ema_f"] > f["ema_s"] if up else f["ema_f"] < f["ema_s"], "EMA trend agrees", "EMA trend against")
    check(f["st_dir"] > 0 if up else f["st_dir"] < 0, "Supertrend agrees", "Supertrend against")
    check(f["macd"] > 0 if up else f["macd"] < 0, "MACD momentum agrees", "MACD momentum against")
    if f["vwap"]:
        check(f["price"] > f["vwap"] if up else f["price"] < f["vwap"], "%s VWAP" % ("above" if up else "below"),
              "%s VWAP" % ("below" if up else "above"))
    if f["cpr"]:
        check(f["price"] > f["cpr"]["tc"] if up else f["price"] < f["cpr"]["bc"],
              "%s CPR pivot" % ("above" if up else "below"), "not %s CPR pivot" % ("above" if up else "below"))
    r = f["rsi"]
    check(50 <= r <= 75 if up else 25 <= r <= 50, "RSI %.0f healthy" % r, "RSI %.0f not ideal" % r)
    if f["rvol_day"] is not None:
        check(f["rvol_day"] >= p.get("min_rvol_day", 1.0), "volume %.1fx normal" % f["rvol_day"],
              "low volume today (%.1fx)" % f["rvol_day"])
    return pts, mx, pro, con, block


def triggers(side, f, prev_close, p):
    """Which chart levels the LAST bar just closed through, in this direction."""
    up = side == "long"
    c = f["price"]
    hits = []
    lv = [("orb", f.get("orh") if up else f.get("orl"), "opening range"),
          ("pdh", f["pdh"] if up else f["pdl"], "yesterday's %s" % ("high" if up else "low")),
          ("vwap", f["vwap"], "VWAP"),
          ("cpr", (f["cpr"] or {}).get("tc" if up else "bc"), "CPR pivot")]
    use = p.get("triggers") or ["orb", "pdh", "vwap", "cpr", "donchian"]
    for name, level, label in lv:
        if name in use and level is not None:
            if (up and c > level >= prev_close) or (not up and c < level <= prev_close):
                hits.append((name, level, label))
    return hits


def describe_levels(f):
    out = {}
    for k in ("pdh", "pdl", "orh", "orl", "vwap", "st_line"):
        if f.get(k) is not None:
            out[k] = round(f[k], 4)
    if f.get("cpr"):
        out["pivot"] = round(f["cpr"]["pivot"], 4)
    return out


def build_plan(market, p, split, reads, spec, open_dt, regimes=None, top=6):
    """Today's plan: index view + the best-scoring symbols and what would trigger them."""
    tz = market.tz
    view = [dict(r) for n, r in reads.items()]
    cands = []
    for sym in market.symbols:
        if sym not in split or len(split[sym][0]) < 2:
            continue
        day, hist = split[sym]
        try:
            f = facts(day, hist, tz, p, open_dt)
        except Exception:
            continue
        ctx = ctx_for(spec, sym, reads)
        best = None
        for side in (("long", "short") if p.get("allow_short") else ("long",)):
            pts, mx, pro, con, block = score(side, f, ctx, p)
            row = {"symbol": sym, "side": side, "score": pts, "max": mx, "for": pro, "against": con,
                   "blocked": block, "price": round(f["price"], 4), "chg_pct": round(f["chg_pct"], 2),
                   "regime": (regimes or {}).get(sym), "levels": describe_levels(f)}
            if side == "long":
                up = [x for x in (f.get("orh"), f["pdh"], f["day_high"]) if x and x >= f["price"]]
                row["watch"] = "buy on a 5-min close above %s" % _fmt(min(up) if up else f["day_high"])
            else:
                dn = [x for x in (f.get("orl"), f["pdl"], f["day_low"]) if x and x <= f["price"]]
                row["watch"] = "short on a 5-min close below %s" % _fmt(max(dn) if dn else f["day_low"])
            if best is None or (not row["blocked"], row["score"]) > (not best["blocked"], best["score"]):
                best = row
        if best:
            cands.append(best)
    cands.sort(key=lambda r: (r["blocked"] is None, r["score"] / max(1, r["max"])), reverse=True)
    biases = [r["bias"] for n, r in reads.items() if n != "VIX"]
    if not biases:
        head = "No index data right now; trading each chart on its own signals."
    elif all(b == "bullish" for b in biases):
        head = "Indices bullish: looking for BUY setups only in strong stocks."
    elif all(b == "bearish" for b in biases):
        head = "Indices bearish: looking for SELL (short) setups in weak stocks." if p.get("allow_short") \
            else "Indices bearish: shorts are off for this market, so mostly waiting."
    elif all(b == "neutral" for b in biases):
        head = "Indices flat / mixed: only taking A+ setups where almost everything agrees."
    else:
        head = "Indices disagree: trading stocks only in the direction of their own index."
    vm, vnote = vix_mult(reads, p)
    return {"headline": head, "indices": view, "candidates": cands[:top], "min_score": p.get("min_score"),
            "vix_note": vnote}


def _fmt(x):
    if x is None:
        return "-"
    return ("%.5f" % x) if x < 10 else ("%.2f" % x)
