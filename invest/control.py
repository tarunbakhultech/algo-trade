"""Tarun's switches: Auto Buy, Auto Sell, STOP, the MTF dial, top-ups and approvals.

A tap in the Groww tab opens a GitHub issue of this repository with the title filled in
("bot auto_buy off"); submitting it is the command. Everyone can open issues here, so only
those that the owner typed or tapped himself count: his login, and not made through an app.
The commands are public, which is fine for the paper account and not for a real one.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

SWITCH = re.compile(r"bot (auto_buy|auto_sell|stop_all) (on|off)")
DIAL = re.compile(r"bot mtf ([1-4])")
FUND = re.compile(r"bot fund (\d{1,7})")
ANSWER = re.compile(r"bot (yes|no) ([\w.&-]{1,80})")
GMP = re.compile(r"bot gmp ([\w.&-]{1,120}) (-?\d{1,5}(?:\.\d+)?)")


def start(defaults):
    return dict(defaults, decisions={}, deposits=[], gmp={}, seen=0)


def apply(ctl, number, title):
    """One command on top of ctl. Anything that is not a known command changes nothing."""
    t = " ".join(str(title).split())
    if m := SWITCH.fullmatch(t):
        ctl[m[1]] = m[2] == "on"
    elif m := DIAL.fullmatch(t):
        ctl["mtf"] = int(m[1])
    elif (m := FUND.fullmatch(t)) and int(m[1]) > 0:
        ctl["deposits"] = (ctl["deposits"] + [{"id": "issue-%d" % number, "amount": float(m[1])}])[-50:]
    elif m := ANSWER.fullmatch(t):
        ctl["decisions"] = dict(list(ctl["decisions"].items())[-100:], **{m[2]: m[1]})
    elif m := GMP.fullmatch(t):
        ctl["gmp"] = dict(list(ctl["gmp"].items())[-100:], **{m[1]: float(m[2])})


def mine(issue, owner):
    u = issue.get("user") or {}
    return u.get("login") == owner and u.get("type") == "User" and not issue.get("performed_via_github_app") and "pull_request" not in issue


def fetch(repo):
    head = {"Accept": "application/vnd.github+json", "User-Agent": "invest-bot"}
    if os.environ.get("GH_TOKEN"):
        head["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    url = "https://api.github.com/repos/%s/issues?state=all&sort=created&direction=desc&per_page=100&creator=%s" % (repo, repo.split("/")[0])
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code not in (401, 403, 404) or "Authorization" not in head:
            raise
    del head["Authorization"]        # a job token without the issues permission: the list is public anyway
    with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=15) as r:
        return json.loads(r.read())


def read(cfg, last=None, get=fetch):
    """(control, connected). A failed read keeps the last known switches, so a network problem
    can never turn Auto on by itself."""
    known = json.loads(json.dumps(last)) if last and "seen" in last else start(cfg["defaults"])
    repo = cfg["control_repo"]
    try:
        rows = get(repo)
    except Exception as e:
        print("[control] %s" % (("HTTP %s" % e.code) if isinstance(e, urllib.error.HTTPError) else type(e).__name__))
        return known if last else dict(known, auto_buy=False, auto_sell=False), False
    for i in sorted(rows, key=lambda x: x["number"]):
        if i["number"] > known["seen"] and mine(i, repo.split("/")[0]):
            apply(known, i["number"], i["title"])
            known["seen"] = i["number"]
    return known, True
