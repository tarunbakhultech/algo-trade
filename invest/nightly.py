"""The evening job: read every liquid stock, rank them, check the companies and the news, and
write tomorrow's plan (plan.json). It trades nothing."""

from __future__ import annotations

import datetime as dt

import numpy as np

from . import ai, company, data, features, study

KINDS = {"leader": "Leader", "dip": "Turning up from a dip", "penny": "Penny", "dividend": "Dividend", "quick": "MTF"}


def next_session(day, holidays):
    d = day + dt.timedelta(days=1)
    while d.weekday() >= 5 or d.isoformat() in holidays:
        d += dt.timedelta(days=1)
    return d


def chart_facts(M, i):
    g = lambda k: float(M[k][-1, i])
    out = ["6 months %+.0f%%, 12 months %+.0f%%" % (g("mom6") * 100, g("mom12") * 100), "top %d%% by momentum" % max(1, round((1 - g("mom")) * 100)),
           "%.0f%% below the 52-week high" % abs(g("off_high") * 100)]
    return out + [n for n, k in features.IDEAS.items() if M[k][-1, i]]


def candidates(M, rules, n=25):
    """[(kind, column, chart score 0..100)], best first inside each kind."""
    mom, calm, size, ok = (np.nan_to_num(M[k][-1]) for k in ("mom", "calm", "size", "ok"))
    ok = ok > 0
    if rules["score"] == "momentum + calm":
        base = 60 * mom + 40 * calm
    else:
        base = study.score_matrix({k: v[-1:] if getattr(v, "ndim", 0) == 2 else v for k, v in M.items()},
                                  rules["ideas"] if rules["score"] == "momentum + ideas" else [])[0]
        base = np.nan_to_num(base)
    close = np.nan_to_num(M["c"][-1])
    big = size >= rules.get("min_size", 0)
    groups = {"leader": (ok & big & (mom >= 0.8) & (close >= 100), base), "penny": (ok & (mom >= 0.8) & (close < 100), base),
              "dip": (ok & (size >= 0.85) & M["dip_turn"][-1], 50 + 50 * calm), "dividend": (ok & (size >= 0.6) & (close >= 20), base)}
    if rules.get("quick"):
        groups["quick"] = (ok & study.quick_signal({k: v[-1:] for k, v in M.items() if getattr(v, "ndim", 0) == 2}, rules["quick"]["sig"])[0], base)
    out = []
    for kind, (mask, sc) in groups.items():
        idx = np.flatnonzero(mask)
        for i in idx[np.argsort(-sc[idx], kind="stable")][:n if kind == "leader" else 80 if kind == "dividend" else 12]:
            out.append((kind, int(i), float(sc[i])))
    return out


def build(daily, stocks, held, rules, today, holidays, data_dir=None, now=None, get=data.get, ask=None, index=None, log=print):
    now = now or dt.datetime.now(dt.timezone.utc)
    M = features.market({s: r[-800:] for s, r in daily.items()}, last=2)
    M["all_days"] = [r[0] for r in index[-60:]] if index else []
    log("[nightly] %d stocks read, %d liquid" % (len(M["syms"]), int(M["ok"][-1].sum())))
    at = {s: i for i, s in enumerate(M["syms"])}
    cands, raw, broken = candidates(M, rules), {}, 0
    for kind, i, _ in cands:
        s = M["syms"][i]
        if s not in raw:
            raw[s] = company.fetch(stocks[s]["isin"], get) if s in stocks and broken < 3 else {"errors": ["skipped"]}
            broken = broken + 1 if len(raw[s]["errors"]) >= 6 else 0
    picks, health = [], {"company": None, "news": None, "ai": None, "mtf": None}
    try:
        loans = data.mtf_list(get)
    except Exception as e:
        loans, health["mtf"] = {}, str(e)[:160]
    if broken:
        health["company"] = next((r["errors"][0] for r in raw.values() if r["errors"]), "no answer")
    up = True
    if index:
        c = [r[4] for r in index]
        up = c[-1] > sum(c[-200:]) / 200
    seen, rule = set(), rules.get("quick")
    fast = [x for x in cands if x[0] == "quick"]
    for kind, i, sc in [x for x in cands if x[0] != "quick"] + fast:
        s = M["syms"][i]
        price = float(M["c"][-1, i])
        c = company.judge(raw[s], price, today)
        if (s in seen and kind != "quick") or (kind == "dividend" and (c["yield"] or 0) < 4) or (kind in ("penny", "dividend") and c["points"] is None) or c["flags"]:
            continue
        seen.add(s)
        atr = float(M["atr"][-1, i])
        k = min(0.35, (rule["stop"] if kind == "quick" else rules["stop_atr"][kind]) * atr)
        far = rule["r"] if kind == "quick" else rules["target_r"].get(kind)
        picks.append({"symbol": s, "name": stocks[s]["name"], "key": stocks[s]["key"], "kind": kind, "close": round(price, 2), "atr": round(atr, 4),
                      "chart": round(sc / 2, 1), "company": c, "sector": c["sector"], "stop_pct": round(k * 100, 1),
                      "target_pct": round(far * k * 100, 1) if far else None,
                      "chart_facts": chart_facts(M, i), "mtf": kind != "penny" and (stocks[s]["key"] in loans if loans else bool(M["size"][-1, i] >= 0.6)), "news": []})
    try:
        nw = company.news([p["key"] for p in picks], get) if picks else {}
        for p in picks:
            p["news"] = nw.get(p["key"], [])
    except Exception as e:
        health["news"] = str(e)[:160]
    pre = lambda p: p["chart"] + (p["company"]["points"] if p["company"]["points"] is not None else 15)
    top = []
    for p in sorted((p for p in picks if p["kind"] == "quick" and p["mtf"]), key=pre, reverse=True)[:5] + sorted(picks, key=pre, reverse=True):
        if len(top) < 14 and p["symbol"] not in {x["symbol"] for x in top}:
            top.append(p)
    verdicts = {}
    if data_dir:
        verdicts, health["ai"] = ai.review(data_dir, top, now, **({"ask": ask} if ask else {}))
    for p in picks:
        v = verdicts.get(p["symbol"], {})
        p["news_points"] = v.get("news_points", 10)
        p["blocked"] = v.get("block", False)
        p["checked"] = p["symbol"] in verdicts                    # the AI has read its news
        p["score"] = round(pre(p) + p["news_points"], 1)       # 50 chart + 30 company + 20 news
        p["why"] = v.get("why") or "; ".join(p["chart_facts"][:2])
        p["risk"] = v.get("risk") or ""
    picks.sort(key=lambda p: -p["score"])
    calm = up or not rules.get("regime")
    sells = {}
    for s, h in held.items():
        if s not in at:
            continue
        m = float(np.nan_to_num(M["mom"][-1, at[s]]))
        age = (today - dt.date.fromisoformat(h["since"][:10])).days
        if h["kind"] in ("leader", "penny") and m < rules["keep_rank"]:
            sells[s] = "momentum has faded"
        elif h["kind"] == "dip" and age >= 88:
            sells[s] = "no rise in 3 months"
        elif h["kind"] == "quick" and not up:
            sells[s] = "market below its 200 DMA, MTF off"
        elif h["kind"] == "quick" and rule and sum(d > dt.date.fromisoformat(h["since"][:10]).toordinal() for d in M["all_days"]) >= rule["hold"]:
            sells[s] = "MTF limit of %d days reached" % rule["hold"]
        elif verdicts.get(s, {}).get("block"):
            sells[s] = "bad news"
        elif not calm:
            sells[s] = "market below its 200 DMA"
    weekly = next_session(today, holidays).isocalendar()[1] != today.isocalendar()[1]
    if not weekly:       # ranks are acted on once a week, as in the backtest; bad news and MTF at once
        sells = {s: w for s, w in sells.items() if w == "bad news" or held[s]["kind"] == "quick"}
    # borrowed money only for a strong share: the tested chart rule, no bad news, a company that is not weak
    quick = [p for p in picks if p["kind"] == "quick" and p["mtf"] and up and p["checked"] and not p["blocked"] and p["news_points"] >= 10
             and (p["company"]["points"] is None or p["company"]["points"] >= 15)]
    picks = [p for p in picks if p["kind"] != "quick"]
    quick_why = None if quick else "The market is below its 200 DMA, so MTF is off" if not up else "The news could not be checked, so no MTF" if not verdicts else "No stock was good enough for MTF today"
    buys = [p for p in picks if calm and not p["blocked"] and p["kind"] in rules["trade"]]
    return {"made": now.isoformat(timespec="seconds"), "day": today.isoformat(), "for": next_session(today, holidays).isoformat(), "calm": calm,
            "buy": buys[:20], "quick": quick[:8], "quick_why": quick_why, "watch": [p for p in picks if p not in buys][:16], "sell": sells, "health": health,
            "read": len(M["syms"]), "liquid": int(M["ok"][-1].sum())}
