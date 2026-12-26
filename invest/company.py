"""Company numbers from Upstox's fundamentals API, turned into points and plain facts.

The backtest cannot judge these (Upstox gives no point-in-time history), so they only shift a
stock's place on the list, and clear red flags take it off.
"""

from __future__ import annotations

import datetime as dt
import re

from . import data


def num(x):
    m = re.search(r"-?\d+(?:\.\d+)?", str(x if x is not None else "").replace(",", ""))
    return float(m.group()) if m else None


def _history(rows, category):
    for r in rows or []:
        if r.get("category") == category:
            return [(h.get("period"), num(h.get("value"))) for h in r.get("history") or [] if num(h.get("value")) is not None]
    return []


def _when(period):
    for f in ("%b %Y", "%b %y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(str(period), f).date()
        except ValueError:
            pass
    return dt.date.min


def newest_first(h):
    return sorted(h, key=lambda x: _when(x[0]), reverse=True)


def fetch(isin, get=data.get):
    """Raw answers; a part that fails is simply missing."""
    out, errors = {}, []
    for name, path in (("ratios", "key-ratios"), ("holders", "share-holdings"), ("actions", "corporate-actions"),
                       ("year", "income-statement?time_period=yearly"), ("quarter", "income-statement?time_period=quarterly"),
                       ("profile", "profile")):
        try:
            out[name] = (get("/v2/fundamentals/%s/%s" % (isin, path)) or {}).get("data")
        except Exception as e:
            errors.append("%s: %s" % (name, str(e)[:160]))
    out["errors"] = errors
    return out


def dividend_yield(actions, price, today):
    paid = 0.0
    for a in actions or []:
        if "dividend" not in str(a.get("name", "")).lower():
            continue
        ex = next((d.get("value") for d in a.get("event_details") or [] if "ex" in str(d.get("name", "")).lower().split()), a.get("expiry_date"))
        if dt.timedelta(0) <= today - _when(ex) <= dt.timedelta(days=365):
            paid += num(a.get("amount")) or 0.0
    return round(paid / price * 100, 2) if price else 0.0


def judge(raw, price, today):
    """{"points": 0..30 or None, "facts": [...], "flags": [...], "yield", "sector"}. Points start in
    the middle, so a number that is missing neither helps nor hurts."""
    ratios = {r.get("name"): (num(r.get("company_value")), num(r.get("sector_value"))) for r in raw.get("ratios") or []}
    year = {k: newest_first(_history((raw.get("year") or {}).get("income_statement"), k)) for k in ("revenue", "net_profit")}
    qtr = {k: newest_first(_history((raw.get("quarter") or {}).get("income_statement"), k)) for k in ("revenue", "net_profit")}
    hold = {k: newest_first(_history(raw.get("holders"), k)) for k in ("promoters", "fii", "mutual_funds")}
    pts, facts, flags, seen = 15.0, [], [], 0

    def add(ok, p, text):
        nonlocal pts, seen
        seen += 1
        pts += p if ok else -p
        facts.append(("+ " if ok else "- ") + text)
    growth = lambda h, i: (h[0][1] / h[i][1] - 1) * 100 if len(h) > i and h[i][1] > 0 else None
    g = growth(year["revenue"], 1)
    if g is not None:
        add(g > 8, 2.5, "saal ki sales %+.0f%%" % g)
    p = year["net_profit"]
    if p:
        if p[0][1] <= 0:
            seen += 1
            pts -= 5
            facts.append("- pichhle saal ghata")
            if len(p) > 1 and p[1][1] <= 0:
                flags.append("2 saal se lagatar ghata")
        else:
            g = growth(p, 1)
            if g is not None:
                add(g > 10, 3, "saal ka profit %+.0f%%" % g)
    g = growth(qtr["net_profit"], 4)
    if g is not None:
        add(g > 10, 3, "is quarter ka profit pichhle saal se %+.0f%%" % g)
    roce = ratios.get("ROCE", (None, None))[0]
    if roce is not None:
        add(roce >= 15, 2.5, "ROCE %.0f%%" % roce)
    pe, spe = ratios.get("P/E", (None, None))
    if pe and spe and pe > 0 and spe > 0:
        add(pe <= 1.3 * spe, 1.5, "P/E %.0f, sector %.0f" % (pe, spe))
    for k, name, w in (("promoters", "promoter", 1.5), ("fii", "FII", 1), ("mutual_funds", "mutual fund", 1)):
        h = hold[k]
        if len(h) > 1:
            d = h[0][1] - h[1][1]
            if abs(d) >= 0.2:
                add(d > 0, w, "%s hissa %+.1f%%" % (name, d))
            if k == "promoters" and d <= -5:
                flags.append("promoter ne %.1f%% hissa becha" % -d)
    prof = raw.get("profile") or {}
    return {"points": round(max(0.0, min(30.0, pts)), 1) if seen >= 3 else None, "facts": facts[:7], "flags": flags,
            "yield": dividend_yield(raw.get("actions"), price, today), "sector": prof.get("sector") or prof.get("sector_name")}


def news(keys, get=data.get):
    """{instrument key: [{"title", "summary", "t", "link"}]}, newest first, last 7 days."""
    out = {}
    for i in range(0, len(keys), 30):
        d = (get("/v2/news?category=instrument_keys&instrument_keys=" + ",".join(data.q(k) for k in keys[i:i + 30])) or {}).get("data") or {}
        for k, rows in d.items():
            rows = sorted(rows or [], key=lambda r: -(r.get("published_time") or 0))
            out[k] = [{"title": str(r.get("heading", ""))[:180], "summary": str(r.get("summary", ""))[:300], "link": r.get("article_link"),
                       "t": dt.datetime.fromtimestamp((r.get("published_time") or 0) / 1000, dt.timezone.utc).isoformat(timespec="minutes")}
                      for r in rows[:6]]
    return out
