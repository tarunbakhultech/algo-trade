"""Does any of it work? Two questions, answered on every liquid NSE share since 2015:

1. ideas(): when a pattern is on, do stocks do better over the next month and quarter than
   the other liquid stocks of that same day? Same question inside the leaders only.
2. simulate(): the real account, Rs 20,000 plus a monthly top-up, whole shares, Groww's
   charges, MTF interest, orders filled the next morning.

The last 24 months are the exam: no rule and no setting is chosen by looking at them.
Known flaw: Upstox lists only shares that still trade, so companies that died are missing
and every absolute return here is too high. Comparisons between rules suffer less.
"""

from __future__ import annotations

import datetime as dt
import json
import math

import numpy as np

from . import allocate, costs, features

SLIP = 0.0015            # each way, on top of charges
EXAM_DAYS = 500


def blocks(days):
    """Row ranges: learn (older half), check (newer half), exam (last 24 months)."""
    first, end = 260, len(days)
    exam = max(first + 2, end - EXAM_DAYS)
    mid = first + (exam - first) // 2
    return {"learn": (first, mid), "check": (mid, exam), "exam": (exam, end)}


def ideas(M, horizon=20, group=None, log=print):
    """Average edge in % per trade (idea on minus idea off, same day), per block, with a t value
    from dates that do not overlap."""
    o, T = M["o"], len(M["days"])
    fwd = np.full(o.shape, np.nan)
    fwd[:T - horizon - 1] = o[1 + horizon:] / o[1:T - horizon] - 1
    fwd = np.clip(fwd, -0.9, 2.0)
    base = M["ok"] & np.isfinite(fwd)
    if group is not None:
        base = base & group
    out = []
    for name, key in features.IDEAS.items():
        flag, res, seen = M[key], {}, []
        for b, (lo, hi) in blocks(M["days"]).items():
            diffs, n = [], 0
            for t in range(lo, hi, horizon):
                on, off = base[t] & flag[t], base[t] & ~flag[t]
                if on.sum() >= 3 and off.sum() >= 3:
                    diffs.append(fwd[t, on].mean() - fwd[t, off].mean())
                    n += int(on.sum())
            seen += diffs if b != "exam" else []
            res[b] = round(float(np.mean(diffs)) * 100, 2) if diffs else None
            res[b + "_n"] = n
        t = float(np.mean(seen) / (np.std(seen, ddof=1) / math.sqrt(len(seen)))) if len(seen) > 5 else 0.0
        old, ex = [res["learn"], res["check"]], res["exam"]
        chosen = None not in old and min(old) > 0 and t >= 2       # decided without the exam
        bad = None not in old and max(old) < 0 and t <= -2
        verdict = ("helps" if (ex or 0) > 0 else "failed exam") if chosen else "hurts" if bad else "no steady help"
        res["chosen"] = chosen
        out.append(dict(res, name=name, key=key, t=round(t, 2), verdict=verdict))
        log("[ideas %2dd] %-46s learn %6s check %6s exam %6s  t %5.2f  n %6d  %s" % (
            horizon, name, res["learn"], res["check"], res["exam"], t, sum(res[b + "_n"] for b in ("learn", "check", "exam")), verdict))
    return out


def score_matrix(M, helps, mom_weight=70):
    """Backtest score 0..100: momentum plus the chart ideas that held up. (Company numbers and
    news have no honest history here, so they are not part of the replay.)"""
    s = np.nan_to_num(M["mom"]) * mom_weight
    if helps:
        s = s + sum(M[k].astype(np.float32) for k in helps) * ((100 - mom_weight) / len(helps))
    return np.where(M["ok"], s, np.nan)


BASE = {"lever": 1.0, "every": 5, "stop_atr": 5.0, "trail": True, "keep_rank": 0.80, "regime": False, "slots": None,
        "start": 20000.0, "monthly": 7500.0, "min_size": 0.0, "max_hold": 0, "target_r": 0.0, "quick": None}


QUICK = {"near high": ("near_high", 0.9), "breakout": ("breakout50", 0.8), "vcp": ("vcp", 0.8)}


def quick_signal(M, name):
    """Shares strong enough for a short MTF trade: the chart pattern plus top momentum."""
    key, mom = QUICK[name]
    return M[key] & M["ok"] & (np.nan_to_num(M["mom"]) >= mom)


def simulate(M, score, cfg, lo, hi, regime=None):
    """Replays the account day by day. Returns yearly returns (time-weighted, so top-ups are not
    counted as profit), worst drop, trades."""
    p = dict(BASE, **cfg)
    O, H, L, C, A, days = M["o"], M["h"], M["l"], M["c"], M["atr"], M["days"]
    mtf_ok = M["size"] >= 0.6   # stand-in for Groww's MTF list: the more traded 40%
    cash, pos, nav, units = p["start"], {}, 1.0, p["start"]
    todo_sell, todo_buy, curve, trades, paid, last_px, stopped = set(), [], [], [], 0.0, {}, {}
    month, qk, todo_quick = None, p["quick"], []
    if qk:
        sig = quick_signal(M, qk["sig"]) & mtf_ok & np.isfinite(score)
    for t in range(lo, hi):
        d = dt.date.fromordinal(days[t])
        if month is not None and d.month != month:
            cash += p["monthly"]
            units += p["monthly"] / nav
        month = d.month
        if t > lo:
            fee = costs.interest(-cash, days[t] - days[t - 1]) if cash < 0 else 0.0
            cash -= fee
            paid += fee

        def close(s, px, why):
            nonlocal cash, paid
            q = pos.pop(s)
            px *= 1 - SLIP
            fee = costs.charge("sell", q["qty"] * px, q["mtf"])
            cash += q["qty"] * px - fee
            paid += fee
            if why != "rank":
                stopped[s] = t   # not bought back for two weeks
            trades.append((q["qty"] * (px - q["entry"]) - fee - q["fee"], px / q["entry"] - 1, t - q["t"], why, q["quick"]))
        # morning: yesterday evening's decisions
        for s in todo_sell:
            if s in pos and O[t, s] == O[t, s]:
                close(s, float(O[t, s]), "rank")
        if todo_buy:
            held = {s: {"value": q["qty"] * last_px[s]} for s, q in pos.items() if not q["quick"]}
            eq = cash + sum(q["qty"] * last_px[s] for s, q in pos.items())
            own = cash + sum(q["quick"] for q in pos.values())       # without what the short MTF trades borrowed
            picks = [{"symbol": s, "price": float(O[t, s]) * (1 + SLIP), "atr": a, "score": sc, "mtf": p["lever"] > 1 and m}
                     for s, a, sc, m in todo_buy if O[t, s] == O[t, s]]
            for o_ in allocate.plan(eq, own, held, picks, p["lever"], p["slots"]):
                s, px = o_["symbol"], float(O[t, o_["symbol"]]) * (1 + SLIP)
                fee = costs.charge("buy", o_["value"], o_["mtf"])
                cash -= o_["value"] + fee
                paid += fee
                a = next(x["atr"] for x in picks if x["symbol"] == s)
                pos[s] = {"qty": o_["qty"], "entry": px, "stop": px * (1 - min(0.35, p["stop_atr"] * a)) if p["stop_atr"] else 0.0,
                          "k": min(0.35, p["stop_atr"] * a), "top": px, "t": t, "mtf": o_["mtf"], "fee": fee, "quick": 0.0, "goal": p["target_r"]}
                last_px[s] = px
        if todo_quick:
            eq = cash + sum(q["qty"] * last_px[s] for s, q in pos.items())
            picks = [{"symbol": s, "price": float(O[t, s]) * (1 + SLIP), "atr": float(A[t - 1, s])} for s in todo_quick if s not in pos and O[t, s] == O[t, s]]
            for o_ in allocate.quick(eq, max(0.0, -cash), sum(1 for q in pos.values() if q["quick"]), picks, qk):
                s, px = o_["symbol"], float(O[t, o_["symbol"]]) * (1 + SLIP)
                fee = costs.charge("buy", o_["value"], True)
                cash -= o_["value"] + fee
                paid += fee
                k = min(0.35, qk["stop"] * float(A[t - 1, s]))
                pos[s] = {"qty": o_["qty"], "entry": px, "stop": px * (1 - k), "k": k, "top": px, "t": t, "mtf": True, "fee": fee, "quick": o_["value"], "goal": qk["r"]}
                last_px[s] = px
        todo_sell, todo_buy, todo_quick = set(), [], []
        # the day itself: the stop order rests at the broker
        for s in list(pos):
            if L[t, s] != L[t, s]:
                continue
            q = pos[s]
            if q["stop"] and L[t, s] <= q["stop"]:
                close(s, min(q["stop"], float(O[t, s])) if q["t"] < t else q["stop"], "stop")
                continue
            goal = q["entry"] * (1 + q["goal"] * q["k"])
            if q["goal"] and H[t, s] >= goal:
                close(s, max(goal, float(O[t, s])) if q["t"] < t else goal, "target")
                continue
            last_px[s] = float(C[t, s])
            q["top"] = max(q["top"], last_px[s])
            if p["trail"] and p["stop_atr"]:
                q["stop"] = max(q["stop"], q["top"] * (1 - q["k"]))
        eq = cash + sum(q["qty"] * last_px[s] for s, q in pos.items())
        gross = eq - cash
        while pos and cash < 0 and eq < 0.27 * gross:   # margin runs short: sell the weakest before the broker does
            s = min(pos, key=lambda x: last_px[x] / pos[x]["entry"])
            close(s, last_px[s], "margin")
            eq = cash + sum(q["qty"] * last_px[x] for x, q in pos.items())
            gross = eq - cash
        nav = max(1e-6, eq / units)
        curve.append((days[t], nav, eq))
        # evening: decide for tomorrow
        calm = regime is None or not p["regime"] or bool(regime[t])
        if (t - lo) % p["every"] == 0 or len(pos) == 0:
            row = score[t]
            for s in pos:
                if pos[s]["quick"]:
                    continue
                if not (M["mom"][t, s] >= p["keep_rank"]) or (p["max_hold"] and t - pos[s]["t"] >= p["max_hold"]):
                    todo_sell.add(s)
            if not calm:
                todo_sell |= set(pos)
        if calm:
            ok = np.isfinite(score[t]) & (np.nan_to_num(M["size"][t]) >= p["min_size"])
            idx = np.flatnonzero(ok)
            best = idx[np.argsort(-score[t, idx], kind="stable")][:25 + len(pos)]
            todo_buy = [(int(s), float(A[t, s]), float(score[t, s]), bool(mtf_ok[t, s])) for s in best
                        if s not in pos and t - stopped.get(int(s), -99) > 10]
        if qk:
            up = regime is None or bool(regime[t])
            todo_sell |= {s for s, q in pos.items() if q["quick"] and (not up or t - q["t"] >= qk["hold"])}
            if up:
                idx = np.flatnonzero(sig[t])
                todo_quick = [int(s) for s in idx[np.argsort(-score[t, idx], kind="stable")][:15] if s not in pos and t - stopped.get(int(s), -99) > 10]
    return report(curve, trades, paid)


def quick_stats(tr):
    if not tr:
        return None
    net = [x[0] / x[4] * 100 for x in tr]
    return {"n": len(tr), "win": round(sum(v > 0 for v in net) / len(net) * 100, 1), "avg_net_pct": round(float(np.mean(net)), 2), "profit": round(sum(x[0] for x in tr))}


def report(curve, trades, paid):
    n = np.array([c[1] for c in curve])
    yrs = max(0.1, (curve[-1][0] - curve[0][0]) / 365.25)
    peak = np.maximum.accumulate(np.insert(n, 0, 1.0))[1:]
    by, start = {}, 1.0
    for d, v, _ in curve:
        by[dt.date.fromordinal(d).year] = v
    years = {}
    for y in sorted(by):
        years[str(y)] = round((by[y] / start - 1) * 100, 1)
        start = by[y]
    wins = [x for x in trades if x[0] > 0]
    loss = -sum(x[0] for x in trades if x[0] <= 0)
    return {"cagr": round((float(n[-1]) ** (1 / yrs) - 1) * 100, 1), "max_dd": round(float((1 - n / peak).max()) * 100, 1), "years": years,
            "trades": len(trades), "win": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
            "pf": round(sum(x[0] for x in wins) / loss, 2) if loss else 0.0, "hold": round(float(np.mean([x[2] for x in trades])), 1) if trades else 0,
            "quick": quick_stats([x for x in trades if len(x) > 4 and x[4]]), "charges": round(paid), "final": round(curve[-1][2]),
            "curve": [[c[0], round(c[1], 4)] for c in curve[::5]]}


def targets(daily, index, rules, log=print):
    """The chosen rules with a fixed profit target of 0 (none), 1, 1.5, 2, 3 or 5 times the stop
    distance. Decide on the years before the exam only."""
    M = features.market(daily)
    lo, (exam, end) = 260, blocks(M["days"])["exam"]
    score, regime = score_matrix(M, rules["ideas"]), above_200(M, index["NIFTY500"])
    cfg = {"stop_atr": rules["stop_atr"]["leader"], "keep_rank": rules["keep_rank"], "min_size": rules["min_size"], "regime": rules["regime"]}
    jobs = [(r, x, a, z) for r in (0.0, 1.0, 1.5, 2.0, 3.0, 5.0) for x, a, z in (("past", lo, exam), ("exam", exam, end))]
    res = run_all(lambda j: simulate(M, score, dict(cfg, target_r=j[0]), j[2], j[3], regime), jobs)
    for j, r in zip(jobs, res):
        log("[target %sR] %-4s cagr %6.1f%%  worst drop %5.1f%%  trades %4d  win %4.1f%%  pf %4.2f  %s" % (
            j[0], j[1], r["cagr"], r["max_dd"], r["trades"], r["win"], r["pf"], r["years"]))


def quicks(daily, index, rules, log=print):
    """Does a short MTF trade on top of the normal account pay? Every trade pays Groww's MTF
    charges and interest. Decide on the years before the exam only."""
    M = features.market(daily)
    lo, (exam, end) = 260, blocks(M["days"])["exam"]
    score, regime = score_matrix(M, rules["ideas"]), above_200(M, index["NIFTY500"])
    cfg = {"stop_atr": rules["stop_atr"]["leader"], "keep_rank": rules["keep_rank"], "min_size": rules["min_size"], "regime": rules["regime"],
           "target_r": rules["target_r"].get("leader", 0.0)}
    grid = [None] + [{"sig": s, "frac": f, "hold": h, "stop": k, "r": r, "slots": 2} for s in QUICK for f in (0.5, 1.0) for h in (10, 20) for k in (3.0, 5.0) for r in (0.0, 2.0)]
    past = run_all(lambda q: simulate(M, score, dict(cfg, quick=q), lo, exam, regime), grid)
    order = sorted(range(1, len(grid)), key=lambda i: -good(past[i]))
    late = run_all(lambda i: simulate(M, score, dict(cfg, quick=grid[i]), exam, end, regime), [0] + order[:3])
    show = lambda r: "score %5.1f  cagr %6.1f%%  worst drop %5.1f%%  trades %4d  short MTF trades %s  %s" % (good(r), r["cagr"], r["max_dd"], r["trades"], r["quick"], r["years"])
    for i in [0] + order:
        log("[quick] past %s\n     %s" % (grid[i], show(past[i])))
    for i, r in zip([0] + order[:3], late):
        log("[quick] exam %s\n     %s" % (grid[i], show(r)))


def robust(daily, index, rules, tries=24, log=print):
    """An account of three to eight stocks depends a lot on luck: one different pick changes every
    later one. So each rule is replayed on many markets with a random tenth of the shares missing,
    and the middle result counts, not a single one. Decide on the years before the exam only."""
    M = features.market(daily)
    lo, (exam, end) = 260, blocks(M["days"])["exam"]
    score, regime = score_matrix(M, rules["ideas"]), above_200(M, index["NIFTY500"])
    base = {"stop_atr": rules["stop_atr"]["leader"], "keep_rank": rules["keep_rank"], "min_size": rules["min_size"], "regime": rules["regime"], "target_r": 5.0}
    q = lambda s, f, h, r: {"quick": {"sig": s, "frac": f, "hold": h, "stop": 5.0, "r": r, "slots": 2}}
    rows = {"no MTF, no target": {"target_r": 0.0}, "no MTF": {}, "MTF near high 0.5x 20d 2R": q("near high", .5, 20, 2.0), "MTF near high 1x 20d 2R": q("near high", 1.0, 20, 2.0),
            "MTF near high 0.5x 20d": q("near high", .5, 20, 0.0), "MTF vcp 0.5x 10d": q("vcp", .5, 10, 0.0), "MTF vcp 1x 10d": q("vcp", 1.0, 10, 0.0), "MTF whole account 2x": {"lever": 2.0}}
    rng = np.random.default_rng(1)
    gone = [rng.random(score.shape[1]) < 0.1 for _ in range(tries)]
    jobs = [(n, i, b) for n in rows for i in range(tries) for b in ("past", "exam")]

    def one(j):
        a, z = (lo, exam) if j[2] == "past" else (exam, end)
        r = simulate(M, np.where(gone[j[1]], np.nan, score), dict(base, **rows[j[0]]), a, z, regime)
        return r["cagr"], r["max_dd"], (r["quick"] or {}).get("avg_net_pct")
    res = dict(zip(jobs, run_all(one, jobs)))
    out = {}
    for n in rows:
        out[n] = {}
        for b in ("past", "exam"):
            x = np.array([res[n, i, b][:2] for i in range(tries)])
            ref = np.array([res["no MTF", i, b][0] for i in range(tries)])
            net = [res[n, i, b][2] for i in range(tries) if res[n, i, b][2] is not None]
            lo_, mid, hi = np.percentile(x[:, 0], [10, 50, 90])
            out[n][b] = {"cagr": round(float(mid), 1), "low": round(float(lo_), 1), "high": round(float(hi), 1), "max_dd": round(float(np.median(x[:, 1])), 1),
                         "beats": round(float((x[:, 0] > ref).mean() * 100)), "trade_net_pct": round(float(np.mean(net)), 2) if net else None}
            log("[robust] %-26s %-4s %s" % (n, b, out[n][b]))
    log("[robust-json] " + json.dumps({"tries": tries, "rows": out}))
    return out


def index_report(M, idx, lo, hi):
    """Buy and hold of an index over the same days."""
    px = {r[0]: r[4] for r in idx}
    c = [(d, px[d]) for d in M["days"][lo:hi] if d in px]
    return report([(d, x / c[0][1], x) for d, x in c], [], 0)


def above_200(M, idx):
    px = {r[0]: r[4] for r in idx}
    c, last = [], np.nan
    for d in M["days"]:
        last = px.get(d, last)
        c.append(last)
    c = np.array(c)
    s = features.roll_mean(np.nan_to_num(c, nan=np.nanmean(c)), 200)
    return np.nan_to_num(c) > np.nan_to_num(s, nan=np.inf)


_JOB = None


def _one(job):
    return _JOB(job)


def run_all(fn, jobs):
    """fn over jobs on every core (the matrices are shared by fork, not copied)."""
    import multiprocessing as mp
    import os
    global _JOB
    _JOB = fn
    with mp.get_context("fork").Pool(os.cpu_count() or 1) as pool:
        return pool.map(_one, jobs, chunksize=1)


def good(r):
    """One number to compare settings: yearly return, minus half of the worst drop."""
    return r["cagr"] - 0.5 * r["max_dd"]


def full(daily, index, log=print):
    """The whole study. Returns the report that the bot and the dashboard read."""
    M = features.market(daily)
    lo, exam = 260, blocks(M["days"])["exam"][0]
    end = len(M["days"])
    day = lambda i: dt.date.fromordinal(M["days"][i]).isoformat()
    log("[study] %d stocks, %s to %s, exam from %s; liquid on an average day: %d" % (
        len(M["syms"]), day(0), day(end - 1), day(exam), M["ok"][lo:].sum(1).mean()))
    leaders = np.nan_to_num(M["mom"]) >= 0.8
    out = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "stocks": len(M["syms"]), "from": day(0),
           "to": day(end - 1), "exam_from": day(exam), "candles": sum(len(r) for r in daily.values())}
    log("-- all liquid stocks, next 20 days, % against the other stocks")
    out["ideas"] = ideas(M, 20, None, log)
    log("-- only the strongest 20% by momentum")
    out["ideas_leaders"] = ideas(M, 20, leaders, log)
    log("-- all, next 60 days")
    ideas(M, 60, None, log)
    chosen = [x["key"] for x in out["ideas_leaders"] if x["chosen"]] or [x["key"] for x in out["ideas"] if x["chosen"]]
    regime = above_200(M, index["NIFTY500"])
    scores = {"momentum": score_matrix(M, []), "momentum + calm": np.where(M["ok"], 60 * np.nan_to_num(M["mom"]) + 40 * np.nan_to_num(M["calm"]), np.nan)}
    if chosen:
        scores["momentum + ideas"] = score_matrix(M, chosen)
    jobs = [{"score": sc, "stop_atr": st, "keep_rank": k, "regime": g, "min_size": m}
            for sc in scores for st in (4.0, 6.0, 9.0) for k in (0.6, 0.8) for g in (False, True) for m in (0.0, 0.5)]
    cut = lambda j: {k: v for k, v in j.items() if k != "score"}
    past = run_all(lambda j: simulate(M, scores[j["score"]], cut(j), lo, exam, regime), jobs)
    order = sorted(range(len(jobs)), key=lambda i: -good(past[i]))
    log("-- %d settings on %s to %s (exam not looked at); best and worst five" % (len(jobs), day(lo), day(exam)))
    show = lambda r: "cagr %6.1f%%  worst drop %5.1f%%  trades %4d  win %4.1f%%  pf %4.2f  hold %5.1f d  %s" % (
        r["cagr"], r["max_dd"], r["trades"], r["win"], r["pf"], r["hold"], r["years"])
    for i in order[:5] + order[-5:]:
        log("%s\n     %s" % (jobs[i], show(past[i])))
    pick = jobs[order[0]]
    c10 = sorted(past[i]["cagr"] for i in order[:10])
    out.update(pick=pick, chosen=chosen, tried=len(jobs), top10_cagr=c10,
               all_cagr=sorted(r["cagr"] for r in past))
    lev = run_all(lambda j: simulate(M, scores[pick["score"]], dict(cut(pick), lever=j[0]), j[1], j[2], regime),
                  [(x, a, b) for x in (1.0, 2.0, 3.0, 4.0) for a, b in ((lo, exam), (exam, end), (lo, end))])
    out["dial"] = {}
    for n, x in enumerate(("1", "2", "3", "4")):
        out["dial"][x] = dict(zip(("past", "exam", "all"), lev[3 * n:3 * n + 3]))
        for b in ("past", "exam"):
            log("[dial %sx] %-4s %s" % (x, b, show(out["dial"][x][b])))
    out["index"] = {b: index_report(M, index["NIFTY500"], a, z) for b, a, z in (("past", lo, exam), ("exam", exam, end), ("all", lo, end))}
    log("[Nifty 500 index] past cagr %.1f%% drop %.1f%% | exam cagr %.1f%% drop %.1f%%" % (
        out["index"]["past"]["cagr"], out["index"]["past"]["max_dd"], out["index"]["exam"]["cagr"], out["index"]["exam"]["max_dd"]))
    # the special buckets Tarun asked for, each alone
    dip = np.where(M["ok"] & M["dip_turn"] & (np.nan_to_num(M["size"]) >= 0.85), 50 + 50 * np.nan_to_num(M["calm"]), np.nan)
    penny = np.where(M["c"] < 100, scores[pick["score"]], np.nan)
    b_jobs = [(n, s, c, a, z) for n, s, c in (("dip", dip, {"keep_rank": -1, "max_hold": 60, "stop_atr": 4.0}), ("penny", penny, cut(pick)))
              for a, z in ((lo, exam), (exam, end))]
    res = run_all(lambda j: simulate(M, j[1], j[2], j[3], j[4], regime), b_jobs)
    out["buckets"] = {"dip": {"past": res[0], "exam": res[1]}, "penny": {"past": res[2], "exam": res[3]}}
    for n, x in out["buckets"].items():
        for b in x:
            log("[%s] %-4s %s" % (n, b, show(x[b])))
            x[b].pop("curve")
    for x in out["index"].values():
        x.pop("curve")
    for x in out["dial"].values():
        x["past"].pop("curve"), x["exam"].pop("curve")
    return out
