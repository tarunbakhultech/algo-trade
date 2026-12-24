"""Traffic signal for real money (India): red = learning, yellow = improving,
green = the paper record is good enough to START small.

Worked out fresh each time from closed paper trades since the Claude upgrade, so
it falls back by itself when results get worse. It never places or enables a
real order: it is advice on the dashboard.
"""

from __future__ import annotations

RULES = {
    "green": {"trades": 100, "pf": 1.5, "dd": 5.0},
    "yellow": {"trades": 30, "pf": 1.1, "dd": 6.0},
    "recent_n": 30, "recent_green_pf": 1.0, "recent_red_pf": 0.8,
}


def merge(rows):
    """One row per trade: a half-booked trade is logged as two rows with one id."""
    out = {}
    for t in rows:
        k = t["id"]
        if k in out:
            out[k]["pnl"] += t["pnl"]
            out[k]["exit_time"] = max(out[k]["exit_time"], t["exit_time"])
        else:
            out[k] = {"pnl": t["pnl"], "exit_time": t["exit_time"], "entry_time": t["entry_time"],
                      "book": t.get("book")}
    return sorted(out.values(), key=lambda t: t["exit_time"])


def pf(trades):
    gw = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gl = -sum(t["pnl"] for t in trades if t["pnl"] < 0)
    return round(gw / gl, 2) if gl else (99.0 if gw else 0.0)


def drawdown(trades, capital):
    eq = peak = capital
    dd = 0.0
    for t in trades:
        eq += t["pnl"]
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)
    return round(dd, 2)


def signal(trades_by_book, capital, lab_passed, since, open_ids=()):
    """trades_by_book: {market: trades.jsonl rows}; lab_passed: {market: bool};
    since: ISO time the current rules went live (None = not yet);
    open_ids: trades still partly open, which do not count yet."""
    rows = [dict(t, book=b) for b, ts in trades_by_book.items() for t in ts
            if since and t["entry_time"] >= since and t["id"] not in open_ids]
    tr = merge(rows)
    n, p, dd = len(tr), pf(tr), drawdown(tr, capital)
    rec = tr[-RULES["recent_n"]:]
    rp = pf(rec)
    # every book that made a real share of the trades must have passed on unseen days
    used = [b for b in trades_by_book if n and sum(1 for t in tr if t["book"] == b) >= 0.2 * n]
    wf = bool(used) and all(lab_passed.get(b) for b in used)
    g, y = RULES["green"], RULES["yellow"]
    checks = [
        {"name": "Kam se kam %d paper trades" % g["trades"], "ok": n >= g["trades"], "now": str(n)},
        {"name": "Profit factor %.1f se upar" % g["pf"], "ok": n > 0 and p > g["pf"], "now": "%.2f" % p if n else "-"},
        {"name": "Drawdown %.0f%% se kam" % g["dd"], "ok": n > 0 and dd < g["dd"], "now": "%.1f%%" % dd if n else "-"},
        {"name": "Walk-forward test pass", "ok": wf, "now": "pass" if wf else "nahi"},
        {"name": "Pichhle %d trades bhi profit mein" % RULES["recent_n"], "ok": n > 0 and rp > RULES["recent_green_pf"],
         "now": "PF %.2f" % rp if n else "-"},
    ]
    if all(c["ok"] for c in checks):
        color = "green"
    elif n >= y["trades"] and p > y["pf"] and dd < y["dd"] and rp >= RULES["recent_red_pf"]:
        color = "yellow"
    else:
        color = "red"
    out = {"color": color, "since": since, "trades": n, "pf": p, "dd_pct": dd, "recent_pf": rp,
           "pnl": round(sum(t["pnl"] for t in tr), 2), "win_rate": round(sum(t["pnl"] > 0 for t in tr) / n * 100, 1) if n else 0.0,
           "checks": checks, "start_inr": None, "note": None}
    if color == "green":
        start = 30000 if n >= 200 and p >= 2.0 and dd < 4 else 20000 if n >= 150 and p >= 1.7 else 10000
        out["start_inr"] = start
        out["note"] = ("Rs %s se shuru kar sakte ho. Har 25 aur trades ke baad signal green hi rahe to Rs 5,000 aur jodo; "
                       "yellow ya red ho to ruk jao." % format(start, ","))
    elif color == "yellow":
        out["note"] = "Sudhar dikh raha hai, par abhi real paisa mat lagao."
    else:
        out["note"] = "Abhi sirf paper. Real paisa bilkul mat lagao."
    return out
