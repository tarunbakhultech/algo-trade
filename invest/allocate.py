"""How the money is split. Pure arithmetic, shared by the backtest, the paper account and Groww.

All money is put to work: when a slot is free the best stock on the list gets it. A higher
score gets more, a jumpier stock gets less, and small accounts hold few stocks because every
sale costs a flat Rs 20 + GST.
"""

from __future__ import annotations

SPARE = 0.015        # kept for charges
MAX_SHARE = 0.45     # of the whole book in one stock
MAX_SECTOR = 2       # stocks of one sector
QUICK_MIN = 4000.0   # pledge and unpledge cost Rs 47, a smaller MTF trade cannot earn that back
PENNY_SHARE = 0.20   # of the book in all penny stocks together


def slots(gross):
    """3 stocks at Rs 20,000, one more for every Rs 10,000, at most 8."""
    return max(2, min(8, 3 + int(max(0.0, gross - 20000) // 10000)))


def weight(score, atr_pct):
    """score 0..100. Risk parity, tilted towards the better score."""
    return (0.5 + score / 100.0) / max(0.012, min(0.06, atr_pct))


def quick(equity, loan, n_held, picks, rule):
    """Short MTF trades with borrowed money only. rule: "frac" of the own money may be borrowed in
    all, in at most "slots" shares. Returns orders like plan()."""
    room, free, out = equity * rule["frac"] - loan, rule["slots"] - n_held, []
    for p in picks:
        if free <= 0:
            break
        qty = int(room / free // p["price"])
        if qty * p["price"] < QUICK_MIN:
            qty = int(room // p["price"])          # one real position beats two tiny ones
        if qty * p["price"] < QUICK_MIN:
            continue
        out.append({"symbol": p["symbol"], "qty": qty, "value": qty * p["price"], "mtf": True})
        room -= qty * p["price"]
        free -= 1
    return out


def plan(equity, cash, held, picks, lever=1.0, n_slots=None):
    """Orders to buy now.

    equity: own money (cash + shares - loan); cash: may be negative, that is the MTF loan;
    held: {symbol: {"value", "sector", "penny"}}; picks best first: {"symbol", "price", "atr",
    "score", "sector", "penny", "mtf"}. Returns [{"symbol", "qty", "value", "mtf"}]."""
    book = equity * lever * (1 - SPARE)
    room = min(book - sum(h["value"] for h in held.values()), cash + equity * (lever - 1) - book * SPARE)
    n = n_slots or slots(book)
    free = n - len(held)
    chosen, sectors = [], {}
    for h in held.values():
        sectors[h.get("sector")] = sectors.get(h.get("sector"), 0) + 1
    penny = sum(h["value"] for h in held.values() if h.get("penny"))
    for p in picks:
        if len(chosen) >= free:
            break
        if p["symbol"] in held or p["price"] > book * MAX_SHARE:
            continue
        if p.get("sector") and sectors.get(p["sector"], 0) >= MAX_SECTOR:
            continue
        if p.get("penny") and penny >= book * PENNY_SHARE * 0.9:
            continue
        chosen.append(p)
        sectors[p.get("sector")] = sectors.get(p.get("sector"), 0) + 1
    out, own = [], max(0.0, cash)
    total = sum(weight(p["score"], p["atr"]) for p in chosen)
    for p in chosen:
        w = weight(p["score"], p["atr"])
        amount = min(room * w / total if total else 0, book * MAX_SHARE)
        if p.get("penny"):
            amount = min(amount, book * PENNY_SHARE - penny)
        if not p.get("mtf", False):
            amount = min(amount, own / (1 + SPARE))   # a stock Groww does not fund needs our own cash
        qty = int(amount // p["price"])
        if qty * p["price"] < max(1500.0, 0.05 * book):   # charges would eat a smaller one
            total -= w
            continue
        value = qty * p["price"]
        out.append({"symbol": p["symbol"], "qty": qty, "value": value, "mtf": bool(p.get("mtf")) and value > own})
        own = max(0.0, own - value)
        room -= value
        total -= w
        penny += value if p.get("penny") else 0
    # whole shares leave change: spend it on more of what was just picked
    price = {p["symbol"]: p for p in chosen}
    for o in out:
        p = price[o["symbol"]]
        cap = min(book * MAX_SHARE - o["value"], book * PENNY_SHARE - penny if p.get("penny") else book)
        more = int(min(room, cap, room if p.get("mtf") else own) // p["price"])
        if more > 0:
            o["qty"] += more
            o["value"] += more * p["price"]
            room -= more * p["price"]
            penny += more * p["price"] if p.get("penny") else 0
            own = max(0.0, own - more * p["price"])
    return out
