"""The playbook: the setups that survived the multi-year study, and the rules that
turn the study into live (paper) trading.

The weekly trainer (scripts/run.py study) writes <market>/study.json. When the whole
book, replayed in rupees, made money in the check and exam blocks and in most years,
the playbook is approved and the bot trades it at small size. If a later training no
longer supports it, the approval disappears by itself and the older Strategy Lab
gate decides again. The daily loss limit, the circuit breaker, the hard stop and
Claude's veto stay above all of this.
"""

from __future__ import annotations

import datetime as dt

MAX_AGE_DAYS = 16          # a playbook that was not re-trained for two weeks is not trusted
_RUN = {"trade": True, "target_r": 50, "trail_atr": 2.5, "trail_start_r": 1.0, "stop_mult": 1.0, "risk_mult": 1.0}

# Same trade in the study, the replay and live: stop behind structure, no fixed target,
# a 2.5 ATR trailing stop after +1R, out before the close. Risk per trade is far below the old rules (see SIZES).
RULES = {
    "setup": "playbook", "exit_run": True, "target_r": 50, "max_target_r": 50, "max_hold_minutes": 400, "opt_trail_atr": 2.5,
    "opt_trail_start_r": 1.0, "partial_r": 0, "prem_stop_pct": 60, "hedge_mode": "off", "sweep_add": False, "lock_costs": False,
    "no_entries_first_min": 15, "no_entries_last_min": 75, "risk_per_trade_pct": 0.5, "max_trade_risk_pct": 1.0,
    "one_lot_min_mult": 0.2,  # after a weak run one small lot stays allowed, or the bot could never recover
}
BRAIN = {"daily_target_pct": 50.0, "regimes": {k: dict(_RUN) for k in ("trend", "range", "volatile", "choppy")}}
# (risk per trade %, most for one lot %). The risk manager takes the biggest size whose worst
# year BEFORE the exam stayed within MAX_DD; the exam year only checks that choice.
SIZES = ((0.5, 1.0), (0.4, 0.8), (0.3, 0.6), (0.25, 0.5))
MAX_DD = 15.0          # close to the live hard stop (12%), so that a normal bad year does not reach far past it
NO_BRAKES = {"weekly_goal_pct": 100.0, "drawdown_cut_pct": [90.0, 95.0], "recent_bad_avg_r": -9.0}


def params(p, book, replay=False):
    """p with the playbook's rules on top. replay=True takes the drawdown brakes off, so a
    bad month cannot hide what happens in the months after it."""
    q = dict(p, **RULES, playbook=book["entries"], confluence=book["ideas"])
    if book.get("size"):
        q["risk_per_trade_pct"], q["max_trade_risk_pct"] = book["size"]
    q["brain"] = dict(p.get("brain") or {}, **BRAIN, **(NO_BRAKES if replay else {}))
    return q


def draft(study, blind=False):
    """The book the study suggests: setups that held up before the exam and in it.
    blind=True ignores the exam: what we would have picked a year ago. Its newest year is
    the honest test, because the normal draft has already seen the exam."""
    c = study.get("confluence") or {}
    keep = [x for x in c.get("setups") or [] if x["setup"] != "all"
            and (x["before_t"] >= 1.65 if blind else x["verdict"] != "rejected")]
    if not keep:
        return None
    return {"ideas": c["ideas"], "entries": [{"setup": x["setup"], "k": x["k"], "verdict": x["verdict"]} for x in keep]}


def pick_size(by_size):
    """Largest size (first in SIZES) with every year before the exam within MAX_DD, else the smallest."""
    for s in SIZES:
        y = by_size[s]
        if max(y[k]["max_dd_pct"] for k in sorted(y)[:-1]) < MAX_DD:
            return s
    return SIZES[-1]


def approve(new, old, blind):
    """(approved, checks) from the yearly replays, newest year last."""
    ys = sorted(new)
    r = [new[y]["return_pct"] for y in ys]
    checks = {
        "money in the newest year": r[-1] > 0,
        "money in the newest year when picked blind": blind[ys[-1]]["return_pct"] > 0,
        "money in the last 2 years together": sum(r[-2:]) > 0,
        "at least 4 of 5 years positive": len(r) >= 4 and sum(x > 0 for x in r) >= len(r) - 1,
        "better than the old rules": sum(r) > sum(old[y]["return_pct"] for y in ys),
        "worst drop in a year below 15%": max(new[y]["max_dd_pct"] for y in ys) < MAX_DD,
        "enough trades (100+ a year)": min(new[y]["trades"] for y in ys) >= 100,
    }
    return all(checks.values()), checks


def nothing_works(store, now):
    """True when a fresh training tried every setup on all history and none survived. The
    Lab's 20 recent days must not overrule five years, so that market only watches."""
    st = store.read_json("study.json", {}) or {}
    if not st.get("at") or "confluence" not in st or now - dt.datetime.fromisoformat(st["at"]) >= dt.timedelta(days=MAX_AGE_DAYS):
        return False
    return draft(st) is None


def active(store, now):
    """The approved, fresh playbook for live use, or None."""
    st = store.read_json("study.json", {}) or {}
    b = st.get("playbook") or {}
    if not b.get("approved") or not st.get("at"):
        return None
    return b if now - dt.datetime.fromisoformat(st["at"]) < dt.timedelta(days=MAX_AGE_DAYS) else None
