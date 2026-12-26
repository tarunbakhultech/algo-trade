"""Open and coming IPOs, with a simple go / no-go.

Rule (docs/GROWW_AUTO_PLAN.md, section 6): grey-market premium of 15%+ and 30x+ total
subscription. Upstox gives the subscription; no official source gives the premium, so it is
typed in on the dashboard, and without it an IPO never gets further than "dekho".
"""

from __future__ import annotations

import datetime as dt

from . import data
from .company import num

MIN_SUB, MIN_GMP = 30.0, 15.0


def verdict(sub, gmp_pct, last_day):
    if sub is not None and sub >= MIN_SUB and gmp_pct is not None and gmp_pct >= MIN_GMP:
        return "apply"
    if last_day and (sub is None or sub < 10):
        return "skip"
    return "watch"


def fetch(today, gmp=None, get=data.get):
    gmp, out = gmp or {}, []
    for status in ("open", "upcoming"):
        for r in (get("/v2/ipos?records=30&status=" + status) or {}).get("data") or []:
            d = {}
            try:
                d = (get("/v2/ipos/" + data.q(r["id"])) or {}).get("data") or {}
            except Exception as e:
                print("[ipo] %s: %s" % (r.get("id"), str(e)[:120]))
            hi = num(r.get("maximum_price"))
            lot = num(d.get("minimum_quantity") or d.get("lot_size"))
            sub, prem = num(r.get("total_subscription")), num(gmp.get(r["id"]))
            pct = round(prem / hi * 100, 1) if prem is not None and hi else None
            end = str(r.get("bidding_end_date") or "")[:10]
            out.append({"id": r["id"], "name": r.get("name"), "status": status, "type": r.get("issue_type"), "price": hi,
                        "lot_cost": round(hi * lot) if hi and lot else None, "open": r.get("bidding_start_date"), "close": end,
                        "listing": (d.get("timeline") or {}).get("listing_date"), "subscription": sub, "gmp_pct": pct,
                        "verdict": verdict(sub, pct, status == "open" and end <= today.isoformat())})
    return out
