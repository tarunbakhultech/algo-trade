"""The paper account of the Auto Investor: one tick() a minute while the market is open.

Every evening invest/nightly.py writes plan.json (what to buy, what to let go). tick() then
  1. applies top-ups and the owner's answers,
  2. sells what hit its stop loss (always, also with Auto Sell off),
  3. sells what the plan let go, 4. buys the best names with all free money,
  5. borrows (MTF) for a few days when the plan found a share strong enough for it.
With a switch OFF the order becomes a card that waits for a yes. State is a plain dict so that
the same steps can be tested without a market.
"""

from __future__ import annotations

import datetime as dt

from . import allocate, costs
from .data import IST

SLIP = 0.001
OPEN_FROM = dt.time(9, 20)     # let the first five minutes settle
LAST_ENTRY = dt.time(15, 15)
MOVED = 0.01                   # an approved price that ran away more than this is asked again


def new_state(cfg, now):
    return {"mode": "paper", "started": now.isoformat(timespec="seconds"), "cash": float(cfg["start"]), "put_in": float(cfg["start"]),
            "positions": {}, "cards": {}, "done_deposits": [], "trades": [], "log": [], "curve": [], "charges": 0.0, "stopped": {},
            "units": float(cfg["start"]), "last_day": None, "sold_plan": None}


def equity(st):
    return st["cash"] + sum(p["qty"] * p["last"] for p in st["positions"].values())


def say(st, now, text, tone=None):
    st["log"] = (st["log"] + [{"t": now.isoformat(timespec="seconds"), "text": text, "tone": tone}])[-80:]


def deposit(st, amount, now, why):
    nav = equity(st) / st["units"] if st["units"] else 1.0
    st["cash"] += amount
    st["put_in"] += amount
    st["units"] += amount / nav
    say(st, now, "%s: Rs %s" % (why, format(round(amount), ",")), "go")


def buy(st, pick, qty, price, mtf, now):
    px = price * (1 + SLIP)
    fee = costs.charge("buy", qty * px, mtf)
    st["cash"] -= qty * px + fee
    st["charges"] += fee
    k = pick["stop_pct"] / 100
    st["positions"][pick["symbol"]] = {
        "name": pick.get("name"), "key": pick["key"], "qty": qty, "entry": round(px, 2), "stop": round(px * (1 - k), 2), "k": k, "top": px,
        "target": round(px * (1 + pick["target_pct"] / 100), 2) if pick.get("target_pct") else None, "last": price, "mtf": mtf, "fee": round(fee, 2), "kind": pick["kind"],
        "quick": round(qty * px, 2) if pick["kind"] == "quick" else 0.0, "sector": pick.get("sector"), "penny": pick["kind"] == "penny", "why": pick.get("why"), "since": now.isoformat(timespec="seconds"),
        "last_close": None, "last_date": None}
    say(st, now, "KHAREEDA %s: %d share, Rs %.2f par, SL Rs %.2f" % (pick["symbol"], qty, px, px * (1 - k)), "go")


def sell(st, sym, price, now, why):
    p = st["positions"].pop(sym)
    px = price * (1 - SLIP)
    fee = costs.charge("sell", p["qty"] * px, p["mtf"])
    st["cash"] += p["qty"] * px - fee
    st["charges"] += fee
    pnl = p["qty"] * (px - p["entry"]) - fee - p["fee"]
    st["trades"].append({"symbol": sym, "kind": p["kind"], "qty": p["qty"], "entry": p["entry"], "exit": round(px, 2), "in": p["since"],
                         "out": now.isoformat(timespec="seconds"), "pnl": round(pnl, 2), "pct": round((px / p["entry"] - 1) * 100, 2), "why": why})
    if why != "plan":
        st["stopped"][sym] = now.date().isoformat()
    say(st, now, "BECHA %s: %s, Rs %+.0f" % (sym, {"stop": "stop loss", "target": "target poora", "plan": "plan se bahar", "margin": "margin kam"}.get(why, why), pnl),
        "go" if pnl > 0 else "stop")


def card(st, cid, now, **info):
    """A question for the owner; asked once a day, and gone at the close."""
    if cid not in st["cards"]:
        st["cards"][cid] = dict(info, id=cid, at=now.isoformat(timespec="seconds"), status="open")
        say(st, now, info["title"], "wait")
    return st["cards"][cid]


def answered(st, cid, ctl):
    c = st["cards"].get(cid)
    return ctl["decisions"].get(cid) if c and c["status"] == "open" else None


def split_adjust(st, sym, candle_open, history):
    """A 1:1 bonus halves the price overnight; that is not a loss. history(sym, date) gives the
    old close on today's scale."""
    p = st["positions"][sym]
    if not p["last_close"] or candle_open / p["last_close"] > 0.82:
        return True
    old = history(sym, p["last_date"])
    if not old:
        return False              # cannot tell yet: do nothing with this stock now
    f = old / p["last_close"]
    if f < 0.9:
        p["qty"] = int(round(p["qty"] / f))
        for k in ("entry", "stop", "top", "target", "last"):
            p[k] = p[k] * f if p[k] else p[k]
        say(st, dt.datetime.now(dt.timezone.utc), "%s mein bonus/split: ab %d share" % (sym, p["qty"]))
    p["last_close"] = old
    return True


def tick(st, plan, ctl, bars, now, history=lambda s, d: None, rule=None):
    """bars: {symbol: [[iso time, o, h, l, c], ...]} today's candles, oldest first. Returns st."""
    ist = now.astimezone(IST)
    today = ist.date().isoformat()
    if st["last_day"] != today:
        if st["last_day"]:
            days = (ist.date() - dt.date.fromisoformat(st["last_day"])).days
            fee = costs.interest(-st["cash"], days) if st["cash"] < 0 else 0.0
            if fee:
                st["cash"] -= fee
                st["charges"] += fee
        st["cards"] = {k: c for k, c in st["cards"].items() if c["at"][:10] == today}
        st["last_day"] = today
    for d in ctl["deposits"]:
        if d["id"] not in st["done_deposits"]:
            st["done_deposits"].append(d["id"])
            deposit(st, d["amount"], now, "Fund joda")
    price = {s: b[-1][4] for s, b in bars.items() if b}
    # stops and targets, candle by candle since the last look
    for s in list(st["positions"]):
        p = st["positions"][s]
        new = [b for b in bars.get(s, []) if b[0] > max(p.get("seen") or "", p["since"])]
        if not new or not split_adjust(st, s, bars[s][0][1], history):
            continue
        for b in new:
            p["seen"] = b[0]
            p["last"] = b[4]
            if b[3] <= p["stop"]:
                sell(st, s, min(p["stop"], b[1]), now, "stop")
                break
            if p["target"] and b[2] >= p["target"]:
                sell(st, s, max(p["target"], b[1]), now, "target")
                break
        else:
            if ist.time() >= dt.time(15, 29):
                p["last_close"], p["last_date"] = p["last"], today
                p["top"] = max(p["top"], p["last"])
                if p["kind"] != "dip":
                    p["stop"] = round(max(p["stop"], p["top"] * (1 - p["k"])), 2)
    eq = equity(st)
    while st["positions"] and st["cash"] < 0 and eq < 0.27 * (eq - st["cash"]):
        s = min(st["positions"], key=lambda x: st["positions"][x]["last"] / st["positions"][x]["entry"])
        sell(st, s, st["positions"][s]["last"], now, "margin")
        eq = equity(st)
    fresh = plan and plan.get("for") and plan["for"] <= today and (ist.date() - dt.date.fromisoformat(plan["for"])).days <= 4
    if fresh and OPEN_FROM <= ist.time() <= LAST_ENTRY and not ctl["stop_all"]:
        _sales(st, plan, ctl, price, now)
        _buys(st, plan, ctl, price, now, rule)
    nav = equity(st) / st["units"] if st["units"] else 1.0
    if st["curve"] and st["curve"][-1][0] == today:
        st["curve"][-1] = [today, round(nav, 4), round(equity(st))]
    else:
        st["curve"].append([today, round(nav, 4), round(equity(st))])
    st["updated"] = now.isoformat(timespec="seconds")
    return st


def _sales(st, plan, ctl, price, now):
    for s, why in (plan.get("sell") or {}).items():
        if s not in st["positions"] or s not in price or st["positions"][s]["since"][:10] > plan["made"][:10]:
            continue
        if not ctl["auto_sell"]:
            cid = "S-%s-%s" % (plan["for"], s)
            p = st["positions"][s]
            card(st, cid, now, side="sell", symbol=s, qty=p["qty"], price=price[s], why=why, title="Bechna hai? %s: %s" % (s, why),
                 pnl=round(p["qty"] * (price[s] - p["entry"])))
            ans = answered(st, cid, ctl)
            if ans is None:
                continue
            st["cards"][cid]["status"] = "haan" if ans == "yes" else "na"
            if ans == "no":
                continue
        sell(st, s, price[s], now, "plan")


def wanted(st, plan, price, now, rule=None):
    """(picks, orders) at these prices: what the free money buys, then what is worth a short MTF loan
    (rule = rules.quick; None: never borrow)."""
    today = now.astimezone(IST).date().isoformat()
    cool = {s for s, d in st["stopped"].items() if (dt.date.fromisoformat(today) - dt.date.fromisoformat(d)).days < 14}
    no = {c["symbol"] for c in st["cards"].values() if c["side"] == "buy" and c["status"] == "na"}
    sold = {t["symbol"] for t in st["trades"][-20:] if t["out"][:10] == today}
    skip = cool | no | sold | {s for s, p in st["positions"].items() if p.get("quick")}
    fit = lambda rows: [dict(p, price=price[p["symbol"]] * (1 + SLIP), penny=p["kind"] == "penny") for p in rows or []
                        if p["symbol"] in price and p["symbol"] not in skip and price[p["symbol"]] <= p["close"] * 1.04]
    picks = fit(plan.get("buy"))
    held = {s: {"value": p["qty"] * p["last"], "sector": p.get("sector"), "penny": p["penny"]} for s, p in st["positions"].items() if not p.get("quick")}
    eq, lent = equity(st), sum(p.get("quick") or 0.0 for p in st["positions"].values())
    orders = allocate.plan(eq, st["cash"] + lent, held, [dict(p, mtf=False) for p in picks])
    if not rule:
        return picks, orders
    left = st["cash"] - sum(o["value"] for o in orders)
    taken = set(st["positions"]) | {o["symbol"] for o in orders}
    fast = [p for p in fit(plan.get("quick")) if p["symbol"] not in taken]
    more = allocate.quick(eq, max(0.0, -left), sum(1 for p in st["positions"].values() if p.get("quick")), fast, rule)
    new = {o["symbol"] for o in more}
    return [p for p in picks if p["symbol"] not in new] + [p for p in fast if p["symbol"] in new], orders + more


def _closing(plan):
    return {p["symbol"]: p["close"] for p in (plan.get("quick") or []) + plan["buy"]}


def preview(st, plan, ctl, now, rule=None):
    """{symbol: {"qty", "value", "mtf"}} at the last closing prices, for the picks list."""
    if not plan or ctl["stop_all"]:
        return {}
    _, orders = wanted(st, plan, _closing(plan), now, rule)
    return {o["symbol"]: {"qty": o["qty"], "value": round(o["value"]), "mtf": o["mtf"]} for o in orders}


def suggest(st, plan, ctl, now):
    """The smallest top-up (steps of Rs 1,000, up to Rs 25,000) that lets the bot own one more good
    share, or None. Bad or doubtful news: no suggestion."""
    if not plan or ctl["stop_all"]:
        return None
    price = _closing(plan)
    base = {o["symbol"] for o in wanted(st, plan, price, now)[1]}
    for add in range(1000, 26000, 1000):
        picks, orders = wanted(dict(st, cash=st["cash"] + add), plan, price, now)
        for o in orders:
            p = next(x for x in picks if x["symbol"] == o["symbol"])
            if o["symbol"] not in base and p.get("news_points", 10) >= 10:
                return {"amount": add, "symbol": o["symbol"], "name": p.get("name"), "qty": o["qty"], "value": round(o["value"]), "price": p["close"],
                        "stop": round(p["close"] * (1 - p["stop_pct"] / 100), 2), "target": round(p["close"] * (1 + p["target_pct"] / 100), 2) if p.get("target_pct") else None,
                        "why": p.get("why"), "risk": p.get("risk"), "good_news": p.get("news_points", 10) >= 13, "checked": bool(p.get("checked"))}
    return None


def _buys(st, plan, ctl, price, now, rule):
    picks, orders = wanted(st, plan, price, now, rule)
    today = now.astimezone(IST).date().isoformat()
    for o in orders:
        s = o["symbol"]
        pick = next(p for p in picks if p["symbol"] == s)
        px = price[s]
        if ctl["auto_buy"]:
            buy(st, pick, o["qty"], px, o["mtf"], now)
            continue
        n = sum(1 for c in st["cards"].values() if c["side"] == "buy" and c["symbol"] == s)
        cid = "B-%s-%s" % (today, s) + ("-%d" % n if n > 1 else "")
        c = card(st, cid, now, side="buy", symbol=s, name=pick.get("name"), kind=pick["kind"], qty=o["qty"], price=round(px, 2), value=round(o["value"]),
                 mtf=o["mtf"], stop=round(px * (1 - pick["stop_pct"] / 100), 2), target=round(px * (1 + pick["target_pct"] / 100), 2) if pick.get("target_pct") else None,
                 why=pick.get("why"), risk=pick.get("risk"), title="Khareedna hai? %s, %d share, Rs %s" % (s, o["qty"], format(round(o["value"]), ",")))
        if answered(st, cid, ctl) == "no":
            c["status"] = "na"
        elif answered(st, cid, ctl) == "yes":
            if px > c["price"] * (1 + MOVED):
                c["status"] = "bhaav badh gaya"
                card(st, "B-%s-%s-%d" % (today, s, n + 1), now, **{k: v for k, v in dict(c, price=round(px, 2), value=round(o["value"]), qty=o["qty"],
                     title="%s ka bhaav badh gaya, phir bhi lena hai?" % s).items() if k not in ("id", "at", "status")})
            else:
                c["status"] = "haan"
                buy(st, pick, min(c["qty"], o["qty"]), px, o["mtf"], now)
