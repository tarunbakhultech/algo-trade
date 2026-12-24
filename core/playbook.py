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
# a 2.5 ATR trailing stop after +1R, out before the close. Risk is half of the old rules.
RULES = {
    "setup": "playbook", "exit_run": True, "target_r": 50, "max_target_r": 50, "max_hold_minutes": 400, "opt_trail_atr": 2.5,
    "opt_trail_start_r": 1.0, "partial_r": 0, "prem_stop_pct": 60, "hedge_mode": "off", "sweep_add": False, "lock_costs": False,
    "no_entries_first_min": 15, "no_entries_last_min": 75, "risk_per_trade_pct": 0.5, "max_trade_risk_pct": 1.0,
    "one_lot_min_mult": 0.2,  # after a weak run one small lot stays allowed, or the bot could never recover
}
BRAIN = {"daily_target_pct": 50.0, "regimes": {k: dict(_RUN) for k in ("trend", "range", "volatile", "choppy")}}
NO_BRAKES = {"weekly_goal_pct": 100.0, "drawdown_cut_pct": [90.0, 95.0], "recent_bad_avg_r": -9.0}


def params(p, book, replay=False):
    """p with the playbook's rules on top. replay=True takes the drawdown brakes off, so a
    bad month cannot hide what happens in the months after it."""
    q = dict(p, **RULES, playbook=book["entries"], confluence=book["ideas"])
    q["brain"] = dict(p.get("brain") or {}, **BRAIN, **(NO_BRAKES if replay else {}))
    return q


def draft(study):
    """The book the study suggests: setups that held up before the exam and in it."""
    c = study.get("confluence") or {}
    keep = [x for x in c.get("setups") or [] if x["setup"] != "all" and x["verdict"] != "rejected"]
    if not keep:
        return None
    return {"ideas": c["ideas"], "entries": [{"setup": x["setup"], "k": x["k"], "verdict": x["verdict"]} for x in keep]}


def approve(new, old):
    """(approved, checks) from the yearly replays, newest year last."""
    ys = sorted(new)
    r = [new[y]["return_pct"] for y in ys]
    checks = {
        "money in the newest year": r[-1] > 0,
        "money in the last 2 years together": sum(r[-2:]) > 0,
        "at least 4 of 5 years positive": len(r) >= 4 and sum(x > 0 for x in r) >= len(r) - 1,
        "better than the old rules": sum(r) > sum(old[y]["return_pct"] for y in ys),
        "worst drop in a year below 25%": max(new[y]["max_dd_pct"] for y in ys) < 25,
        "enough trades (100+ a year)": min(new[y]["trades"] for y in ys) >= 100,
    }
    return all(checks.values()), checks


def active(store, now):
    """The approved, fresh playbook for live use, or None."""
    st = store.read_json("study.json", {}) or {}
    b = st.get("playbook") or {}
    if not b.get("approved") or not st.get("at"):
        return None
    return b if now - dt.datetime.fromisoformat(st["at"]) < dt.timedelta(days=MAX_AGE_DAYS) else None
