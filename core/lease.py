"""Who trades right now: the always-on server or GitHub Actions. Never both.

Both read and write <data>/runner.json, which travels with the journal on the
`data` branch. The server is preferred. GitHub is the backup: it stops as soon as
the server reports in, and takes over when the server has been silent.
"""

from __future__ import annotations

import datetime as dt
import json
import os

FRESH = dt.timedelta(minutes=12)   # the loop reports every 5 minutes


def me():
    return "server" if os.environ.get("ALGO_SERVER") == "1" else "github" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"


def _read(data_dir):
    try:
        with open(os.path.join(data_dir, "runner.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _fresh(t, now):
    return bool(t) and now - dt.datetime.fromisoformat(t) < FRESH


def note(data_dir, host, now, trading=True):
    """Report in. trading=False: 'I am here but not trading' (server waiting, or GitHub done)."""
    if host == "local":
        return
    d = _read(data_dir)
    d[host] = {"seen": now.isoformat(), "trading": now.isoformat() if trading else None}
    with open(os.path.join(data_dir, "runner.json"), "w") as f:
        json.dump(d, f)


def may_trade(data_dir, host, now):
    """(yes / no, why)"""
    d = _read(data_dir)
    if host == "github" and _fresh((d.get("server") or {}).get("seen"), now):
        return False, "the server is running the bot"
    if host == "server" and _fresh((d.get("github") or {}).get("trading"), now):
        return False, "GitHub is still trading; it hands over within a few minutes"
    return True, None
