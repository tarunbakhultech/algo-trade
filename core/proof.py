"""Turns the signal table of core/study.py into verdicts.

For every setup, on trades that never mix between blocks:
  learn (all older years)  pick the exit plan, then up to 3 filters. A filter counts only if
                     it helped in at least 2 of the 3 years and leaves enough trades.
  check (the year before the last)  the whole package must make money here after costs.
  exam (the last 12 months) decides. Nothing is tuned on it.
Then a small "trader score" model is trained on all setups together (ridge
regression on the same chart facts) and has to pass the same check and exam.

Verdicts:  proven    money in all three blocks and check + exam clearly above luck
           practice  money in all three, but could still be luck: half size only
           rejected  everything else
Errors are counted per DAY, because trades of one day win and lose together.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip

import numpy as np

from .features import INFO
from .study import EXITS

BLOCKS = ("learn", "check", "exam")
MIN_T = 1.65          # better than luck at all
SURE_T = 2.5          # "proven": 16 setups are tried, so one would reach 1.65 by luck alone
MIN_KEEP = 0.2        # a filter set must keep at least this share of the setup's trades
MIN_GAIN = 0.02
FEATS = list(INFO)


class Table:
    """The signal table as columns."""

    def __init__(self, rows):
        head, rows = rows[0], rows[1:]
        ix = {h: i for i, h in enumerate(head)}
        self.date = np.array([r[ix["date"]] for r in rows])
        self.setup = np.array([r[ix["setup"]] for r in rows])
        self.symbol = np.array([r[ix["symbol"]] for r in rows])
        self.r = {e: np.clip(np.array([float(r[ix["r:" + e]]) for r in rows]), -3, 10) for e in EXITS}
        self.f = {k: np.array([float(r[ix[k]]) for r in rows]) for k in FEATS}
        self.day = np.unique(self.date, return_inverse=True)[1]
        # years count back from the newest day, so every training has a full 12-month exam
        last = dt.date.fromisoformat(max(set(self.date.tolist())))
        ago = {d: (last - dt.date.fromisoformat(d)).days // 365 for d in set(self.date.tolist())}
        n = np.array([ago[d] for d in self.date.tolist()])
        top = n.max() if (n == n.max()).sum() > 0.1 * (n == 0).sum() else n.max() - 1  # a few leftover days are no year
        n = np.minimum(n, top)
        self.block = np.where(n == 0, 2, np.where(n == 1, 1, 0))
        self.year = np.array(["%s" % (last - dt.timedelta(days=365 * int(k))).strftime("%b %Y") for k in range(int(top) + 1)])[n]
        self.order = [str((last - dt.timedelta(days=365 * k)).strftime("%b %Y")) for k in range(int(top), -1, -1)]


def load(path):
    with gzip.open(path, "rt") as f:
        return Table(list(csv.reader(f)))


def stat(r, day):
    """n, average R, t-value (clustered by day), win rate and profit factor."""
    n = len(r)
    if n < 2:
        return {"n": int(n), "avg_r": 0.0, "t": 0.0, "win": 0.0, "pf": 0.0}
    m = float(r.mean())
    s = np.bincount(day - day.min(), weights=r - m)
    se = float(np.sqrt((s ** 2).sum())) / n
    up, dn = float(r[r > 0].sum()), float(-r[r < 0].sum())
    return {"n": int(n), "avg_r": round(m, 3), "t": round(m / se, 2) if se > 0 else 0.0,
            "win": round(float((r > 0).mean()) * 100, 1), "pf": round(up / dn, 2) if dn > 0 else 99.0}


def candidates(t, mask):
    """[(feature, op, value)] with thresholds from the learn block only."""
    out = []
    for k in FEATS:
        x = t.f[k][mask]
        u = np.unique(x)
        if len(u) < 2:
            continue
        cuts = u if len(u) <= 5 else np.unique(np.round(np.quantile(x, [.2, .4, .6, .8]), 3))
        for c in cuts:
            out += [(k, op, float(c)) for op in (">=", "<=")]
    return out


def ok(t, rule):
    k, op, v = rule
    return t.f[k] >= v if op == ">=" else t.f[k] <= v


def pick_filters(t, base, r, most=3, min_n=200):
    """Greedy on the learn block: the filter that helps most, if it also helped in 2 of 3 years."""
    learn = base & (t.block == 0)
    years = np.unique(t.year[learn])
    rules, keep, total = [], learn.copy(), learn.sum()
    cands = candidates(t, learn)
    while len(rules) < most:
        now = stat(r[keep], t.day[keep])
        by = {y: r[keep & (t.year == y)].mean() if (keep & (t.year == y)).any() else 0 for y in years}
        best = None
        for c in cands:
            if any(c[0] == x[0] for x in rules):
                continue
            k2 = keep & ok(t, c)
            n = k2.sum()
            if n < min_n or n < MIN_KEEP * total or n == keep.sum():
                continue
            s = stat(r[k2], t.day[k2])
            if s["avg_r"] < now["avg_r"] + MIN_GAIN or (best and s["t"] <= best[0]):
                continue
            up = sum(1 for y in years if (k2 & (t.year == y)).sum() >= 20 and r[k2 & (t.year == y)].mean() > by[y])
            if up >= min(2, len(years)):
                best = (s["t"], c, k2)
        if not best or best[0] <= now["t"]:
            break
        rules.append(best[1])
        keep = best[2]
    return rules


def blocks(t, mask, r):
    return {b: stat(r[mask & (t.block == i)], t.day[mask & (t.block == i)]) for i, b in enumerate(BLOCKS)}


def verdict(b, oos):
    if any(b[k]["avg_r"] <= 0 for k in BLOCKS) or b["check"]["n"] < 30 or b["exam"]["n"] < 30:
        return "rejected"
    return "proven" if oos["t"] >= SURE_T else "practice"


def judge(t, mask, r, extra):
    b = blocks(t, mask, r)
    m = mask & (t.block > 0)
    oos = stat(r[m], t.day[m])
    return dict(extra, blocks=b, unseen=oos, verdict=verdict(b, oos))


def setups(t, log=print):
    out = []
    for s in np.unique(t.setup):
        base = t.setup == s
        learn = base & (t.block == 0)
        if learn.sum() < 200:
            continue
        best = max(EXITS, key=lambda e: stat(t.r[e][learn], t.day[learn])["t"])
        r = t.r[best]
        rules = pick_filters(t, base, r)
        keep = base.copy()
        for c in rules:
            keep &= ok(t, c)
        res = judge(t, keep, r, {"setup": str(s), "exit": best, "rules": [list(c) for c in rules]})
        res["raw"] = blocks(t, base, r)
        out.append(res)
        log("[proof] %-14s %-26s %-8s raw %s | filtered %s | unseen t=%.2f | %s" % (
            s, best, res["verdict"], _line(res["raw"]), _line(res["blocks"]), res["unseen"]["t"], rules))
    return sorted(out, key=lambda x: -x["unseen"]["t"])


def _line(b):
    return " ".join("%+.3f(%d)" % (b[k]["avg_r"], b[k]["n"]) for k in BLOCKS)


# --- what each single idea is worth -----------------------------------------------------
IDEAS = [  # (name, rule) tested alone on every setup together: does it help or not?
    ("SMC: internal BOS/CHoCH agrees", ("smc_int", ">=", 1)), ("SMC: major BOS/CHoCH agrees", ("smc_swing", ">=", 1)),
    ("SMC: price at an order block", ("in_ob", ">=", 1)), ("SMC: price at a fair value gap", ("in_fvg", ">=", 1)),
    ("SMC: buy in discount, sell in premium", ("zone", "<=", 0.5)), ("SMC: liquidity just swept", ("sweep", ">=", 1)),
    ("SMC: room of 1.5R to the next liquidity", ("room_r", ">=", 1.5)),
    ("Trend: EMA 9/21 agrees", ("ema_d", ">=", 1)), ("Trend: Supertrend agrees", ("st_d", ">=", 1)),
    ("Trend: 15-minute structure agrees", ("s15", ">=", 1)), ("Trend: 1-hour structure agrees", ("s60", ">=", 1)),
    ("Trend: ADX above 25", ("adx", ">=", 25)), ("Trend: the other index agrees", ("idx_d", ">=", 1)),
    ("Trend: last 5 days agree", ("week_d", ">=", 1)),
    ("Momentum: day already moving our way", ("from_open", ">=", 0.25)), ("Momentum: not chasing (RSI below 70)", ("rsi_d", "<=", 20)),
    ("Volatility: candles bigger than usual", ("atr_x", ">=", 1.0)), ("Volatility: India VIX below 16", ("vix", "<=", 16)),
    ("Volatility: quiet day before (NR7)", ("nr7", ">=", 1)), ("Time: first 2 hours only", ("mins", "<=", 125)),
    ("Time: not after 1:15 PM", ("mins", "<=", 240)), ("Candle: confirming pattern", ("candle", ">=", 1)),
    ("Candle: strong body", ("body", ">=", 0.6)), ("Level: beyond yesterday's high/low", ("beyond_pd", ">=", 1)),
    ("Volume: above normal for the time", ("rvol", ">=", 1.2)),
]


def ideas(t, log=print):
    """Average R with and without each idea, over all setups, per block."""
    e = "trail, till close"
    r, out = t.r[e], []
    for name, rule in IDEAS:
        w = ok(t, rule)
        if w.mean() > 0.98 or w.mean() < 0.01:
            continue
        a, b = blocks(t, w, r), blocks(t, ~w, r)
        diff = {k: round(a[k]["avg_r"] - b[k]["avg_r"], 3) for k in BLOCKS}
        v = "helps" if all(d > 0.01 for d in diff.values()) else "hurts" if all(d < -0.01 for d in diff.values()) else "no steady help"
        out.append({"name": name, "with": {k: a[k]["avg_r"] for k in BLOCKS}, "without": {k: b[k]["avg_r"] for k in BLOCKS},
                    "diff": diff, "n": int(w.sum()), "verdict": v})
        log("[idea] %-42s %-15s with %s | diff %s" % (name, v, _line(a), " ".join("%+.3f" % diff[k] for k in BLOCKS)))
    return sorted(out, key=lambda x: -min(x["diff"].values()))


# --- confluence: how many of the ideas that kept working agree ---------------------------
def steady(t, e="trail, till close"):
    """Ideas that helped in every single year before the exam, by a real margin overall."""
    r, seen, out = t.r[e], t.block < 2, []
    for name, rule in IDEAS:
        w = ok(t, rule) & seen
        if w.sum() < 500 or (seen & ~w).sum() < 500 or any(rule[0] == x[1][0] for x in out):
            continue
        d = [r[w & (t.year == y)].mean() - r[seen & ~w & (t.year == y)].mean() for y in np.unique(t.year[seen])]
        if min(d) > 0 and np.mean(d) >= 0.04:
            out.append((name, rule))
    return out


def confluence(t, log=print):
    """Trade a setup only when at least k steady ideas agree. k comes from the years before
    the exam; the exam then says if it was real. One exit plan for all: the trailing one."""
    ide = steady(t)
    log("[conf] steady ideas: %s" % ", ".join(n for n, _ in ide))
    if len(ide) < 3:
        return {"ideas": [], "setups": []}
    score = sum(ok(t, rule).astype(int) for _, rule in ide)
    seen, out = t.block < 2, []
    for s in ["all"] + [str(x) for x in np.unique(t.setup)]:
        base = np.ones(len(t.day), bool) if s == "all" else t.setup == s
        best = None
        for k in range(len(ide) // 2, len(ide) + 1):
            m = base & (score >= k)
            if (m & seen).sum() < 200:
                break
            for e in ("trail, till close",):
                yrs = [t.r[e][m & (t.year == y)].mean() for y in np.unique(t.year[seen]) if (m & (t.year == y)).sum() >= 20]
                st = stat(t.r[e][m & seen], t.day[m & seen])
                if sum(y > 0 for y in yrs) >= 3 and (best is None or st["t"] > best[0]):
                    best = (st["t"], k, e)
        if not best:
            log("[conf] %-14s nothing held up before the exam" % s)
            continue
        m = base & (score >= best[1])
        res = {"setup": s, "k": best[1], "exit": best[2], "before_t": best[0], "blocks": blocks(t, m, t.r[best[2]])}
        res["years"] = {str(y): stat(t.r[best[2]][m & (t.year == y)], t.day[m & (t.year == y)]) for y in t.order}
        x = res["blocks"]["exam"]
        good = x["avg_r"] > 0 and x["n"] >= 30 and best[0] >= MIN_T
        res["verdict"] = "proven" if good and x["t"] >= SURE_T else "practice" if good else "rejected"
        out.append(res)
        log("[conf] %-14s k>=%d %-26s before t=%.2f | exam t=%.2f pf=%.2f %s | %s" % (s, best[1], best[2], best[0], x["t"], x["pf"], res["verdict"],
            " ".join("%s:%+.3f(%d)" % (y, v["avg_r"], v["n"]) for y, v in res["years"].items())))
    return {"ideas": [[n, list(r)] for n, r in ide], "setups": sorted(out, key=lambda x: -x["blocks"]["exam"]["t"])}


# --- the trader score ---------------------------------------------------------------------
def _design(t, cuts, names):
    cols = [np.ones(len(t.day))]
    for k in FEATS:
        for c in cuts.get(k, []):
            cols.append((t.f[k] > c).astype(float))
    cols += [(t.setup == s).astype(float) for s in names]
    return np.stack(cols, 1)


def train(t, log=print, lam=300.0):
    """Expected R of a trade from the chart facts, trained on the learn block only."""
    e = "trail, till close"
    learn = t.block == 0
    names = [str(s) for s in np.unique(t.setup[learn])]
    cuts = {}
    for k in FEATS:
        x = t.f[k][learn]
        u = np.unique(x)
        if len(u) > 1:
            cuts[k] = [float(c) for c in (u[:-1] if len(u) <= 5 else np.unique(np.round(np.quantile(x, [.2, .4, .6, .8]), 3)))]
    X, y = _design(t, cuts, names), np.clip(t.r[e], -1.5, 4)
    A = X[learn]
    reg = lam * np.eye(A.shape[1])
    reg[0, 0] = 0
    w = np.linalg.solve(A.T @ A + reg, A.T @ y[learn])
    s = X @ w
    bars = {q: float(np.quantile(s[learn], q)) for q in (.5, .7, .8, .9)}
    res = {}
    for q, v in bars.items():
        res[q] = judge(t, s >= v, t.r[e], {"top": "best %d%%" % round(100 - q * 100), "min_score": round(v, 4)})
        log("[model] %-9s score >= %.3f: %s | unseen t=%.2f %s" % (res[q]["top"], v, _line(res[q]["blocks"]), res[q]["unseen"]["t"], res[q]["verdict"]))
    keys = ["base"] + [[k, c] for k in FEATS for c in cuts.get(k, [])] + ["setup:" + n for n in names]
    return {"exit": e, "weights": [[k, round(float(x), 5)] for k, x in zip(keys, w)], "levels": list(res.values())}


def run(path, market, log=print):
    t = load(path)
    dates = np.unique(t.date)
    log("[proof %s] %d signals, %s to %s" % (market, len(t.day), dates[0], dates[-1]))
    out = {"at": dt.datetime.now(dt.timezone.utc).isoformat(), "market": market, "signals": len(t.day),
           "from": str(dates[0]), "to": str(dates[-1]), "sessions": len(dates),
           "years": t.order}
    out["setups"], out["ideas"], out["confluence"], out["model"] = setups(t, log), ideas(t, log), confluence(t, log), train(t, log)
    return out
