"""Tarun's switches: Auto Buy, Auto Sell, STOP, the MTF dial, top-ups and approvals.

They live in control.json in a PRIVATE repository (config/invest.json: control_repo). The phone
writes it, the bot reads it with the secret CONTROL_TOKEN (a fine-grained token for that one
repository). Without the token the defaults from config/invest.json apply.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

CLEAN = {"auto_buy": bool, "auto_sell": bool, "stop_all": bool}


def clean(raw, defaults):
    """Only known fields with sane values; anything else falls back to the default."""
    out = dict(defaults, decisions={}, deposits=[], gmp={})
    if not isinstance(raw, dict):
        return out
    for k, t in CLEAN.items():
        if isinstance(raw.get(k), t):
            out[k] = raw[k]
    if raw.get("mtf") in (1, 2, 3, 4):
        out["mtf"] = raw["mtf"]
    if isinstance(raw.get("decisions"), dict):
        out["decisions"] = {str(k): v for k, v in raw["decisions"].items() if v in ("yes", "no")}
    for d in raw.get("deposits") or []:
        if isinstance(d, dict) and d.get("id") and isinstance(d.get("amount"), (int, float)) and 0 < abs(d["amount"]) <= 1e7:
            out["deposits"].append({"id": str(d["id"]), "amount": float(d["amount"])})
    if isinstance(raw.get("gmp"), dict):
        out["gmp"] = {str(k): v for k, v in raw["gmp"].items() if isinstance(v, (int, float))}
    return out


def read(cfg, last=None):
    """(control, connected). A failed read keeps the last known switches, so a network problem
    can never turn Auto on by itself."""
    tok = os.environ.get("CONTROL_TOKEN", "").strip()
    if not tok:
        return clean(None, cfg["defaults"]), False
    req = urllib.request.Request("https://api.github.com/repos/%s/contents/control.json" % cfg["control_repo"], headers={
        "Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return clean(json.loads(base64.b64decode(json.loads(r.read())["content"])), cfg["defaults"]), True
    except Exception as e:
        print("[control] %s" % (("HTTP %s" % e.code) if isinstance(e, urllib.error.HTTPError) else type(e).__name__))
        return last or dict(clean(None, cfg["defaults"]), auto_buy=False, auto_sell=False), False
