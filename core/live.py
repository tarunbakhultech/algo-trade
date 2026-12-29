"""The control room: what every team member is doing right now.

Nothing here is staged. Each line is written by the code that just did the work (a tick,
a news search, an AI call, a training step), and the charts are the candles the rules read.

Files go to the `live` branch, which holds one commit without history that is replaced
every minute, so the repo does not grow. session.json belongs to the trading loop,
train.json to the Lab and the trainer. Losing any of it never touches trading.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import tempfile
import threading

from . import analysis, features, smc
from .indicators import atr, ema, vwap

_PUSHING = threading.Lock()   # two pushes at once would mix up FETCH_HEAD
NO_DEPLOY = '{"git": {"deploymentEnabled": false}}\n'  # or Vercel would build this branch every minute
KEEP = 60                 # lines of activity kept per file
STATE = {"feed": [], "desks": {}, "charts": {}, "seen": {}}


def say(who, text, now=None, tone=None):
    """One line in the activity feed. A repeat of that member's last line is not written again."""
    if STATE["seen"].get(who) == text:
        return
    STATE["seen"][who] = text
    now = now or dt.datetime.now(dt.timezone.utc)
    STATE["feed"] = (STATE["feed"] + [{"t": now.isoformat(timespec="seconds"), "who": who, "text": text[:220], "tone": tone}])[-KEEP:]


def desk(who, **info):
    STATE["desks"][who] = info


def reset():
    STATE.update(feed=[], desks={}, charts={}, seen={})


# --- the trading loop -------------------------------------------------------------------
def _chart(sym, day, hist, pos):
    bars = (hist + day)[-90:]
    first = max(0, len(bars) - len(day))
    comb = hist[-300:] + day
    off = len(comb) - len(bars)
    ms = smc.market_structure(comb[-300:], 3)
    shift = max(0, len(comb) - 300)
    ev = [{"i": e["i"] + shift - off, "kind": e["kind"], "dir": e["dir"], "level": round(e["level"], 2)}
          for e in ms["events"] if e["i"] + shift - off >= 0][-4:]
    px, a = day[-1].c, atr(comb[-30:], 14)
    side = "long" if ms["trend"] >= 0 else "short"
    out = {"bars": [[int(b.t.timestamp()), round(b.o, 2), round(b.h, 2), round(b.l, 2), round(b.c, 2)] for b in bars],
           "day_start": first, "ema9": round(ema([b.c for b in comb], 9)[-1], 2), "ema21": round(ema([b.c for b in comb], 21)[-1], 2),
           "vwap": round(vwap(day), 2), "events": ev, "trend": ms["trend"],
           "orh": round(max(b.h for b in day[:3]), 2), "orl": round(min(b.l for b in day[:3]), 2),
           "liq_up": smc.next_liquidity(comb, "long", px, min_dist=0.5 * a), "liq_dn": smc.next_liquidity(comb, "short", px, min_dist=0.5 * a)}
    if pos:
        sp = pos["spot"]
        out["trade"] = {"side": sp["side"], "entry": round(sp["entry"], 2), "stop": round(sp["stop"], 2)}
        side = sp["side"]
    return out, side, a


def _ideas(sym, day, hist, side, a, p, market, open_dt, ctx):
    """Which of the playbook's ideas agree right now, for a trade in this direction."""
    if not p.get("confluence") or not a:
        return None
    px = day[-1].c
    sig = {"side": side, "entry": px, "atr": a, "stop": px - 1.5 * a if side == "long" else px + 1.5 * a}
    f = features.describe(sig, day, hist, market.tz, open_dt, ctx)
    return {"side": side, "list": [[n, features.passes(f, [rule])] for n, rule in p["confluence"]],
            "need": min([e["k"] for e in p.get("playbook") or []] or [0])}


def observe(market, state, p, now, split, sess, closed, opened, csplit=None):
    """Called at the end of every tick with what the tick already worked out."""
    kind = "F&O" if getattr(market, "options_engine", False) else "Stocks"
    fmt = lambda t: dt.datetime.fromisoformat(t).astimezone(market.tz).strftime("%H:%M")
    n = sum(1 for d, _ in split.values() if d)
    last = max([d[-1].t for d, _ in split.values() if d] or [now])
    if n:
        say("data", "%s: %d charts, the %s candle arrived and was checked" % (kind, n, last.astimezone(market.tz).strftime("%H:%M")), now)
    reads = analysis.reads_at(csplit, now, market.tz) if csplit else {}
    spec = market.config.get("context") or {}
    if kind == "F&O":
        d = {}
        for sym, (day, hist) in split.items():
            if len(day) < 3:
                continue
            ch, side, a = _chart(sym, day, hist, state["positions"].get(sym))
            ch["ideas"] = _ideas(sym, day, hist, side, a, p, market, sess[0], analysis.ctx_for(spec, sym, reads))
            STATE["charts"][sym] = ch
            word = {1: "up", -1: "down"}.get(ch["trend"], "unclear")
            e = ch["events"][-1] if ch["events"] else None
            yes = sum(1 for _, ok in ch["ideas"]["list"] if ok) if ch["ideas"] else None
            d[sym] = {"trend": ch["trend"], "yes": yes}
            say("chart:" + sym, "Read %s: structure %s%s%s" % (
                sym, word, ", last break %s at %s" % (e["kind"].upper().replace("CHOCH", "CHoCH"), e["level"]) if e else "",
                ", %d/%d ideas agree" % (yes, len(ch["ideas"]["list"])) if ch["ideas"] else ""), now)
        desk("chart", reads=d)
    nw = state.get("news") or {}
    if nw.get("at"):
        from .news import QUERIES
        items = nw.get("items") or []
        desk("news", query=QUERIES.get(market.name, ""), at=nw["at"], ok=nw.get("ok"), items=[
            {k: i.get(k) for k in ("title", "t", "tone", "high")} for i in items[:8]])
        if STATE["seen"].get("news_at:" + kind) != nw["at"]:
            STATE["seen"]["news_at:" + kind] = nw["at"]
            hot = [i["title"] for i in items if i.get("high")]
            say("news", "Searched Google News for %s: %d headlines, %d big%s" % (
                kind, len(items), len(hot), ". " + hot[0][:90] if hot else ""), dt.datetime.fromisoformat(nw["at"]), "wait" if hot else None)
    day, g = state["day"], state.get("gate") or {}
    for x in (day.get("decisions") or [])[-3:]:
        key = "dec:%s%s" % (x["t"], x["symbol"])
        if key in STATE["seen"]:
            continue
        STATE["seen"][key] = 1
        go = x["decision"] == "TRADE"
        say("exec" if go else "risk", "%s %s %s: %s" % (x["symbol"], "long" if x["side"] == "long" else "short", x["setup"], x["why"]),
            now, "go" if go else "stop")
    start = day.get("start_equity") or 1
    risk = sum((pp.get("features") or {}).get("risk_pct", 0) or 0 for pp in state["positions"].values())
    desk("risk:" + kind, open_risk=round(risk, 2), lost=round(max(0.0, -day.get("realized", 0.0)) / start * 100, 2),
         day_limit=p.get("daily_loss_limit_pct", 2.0), dd=g.get("dd_pct"), breaker=bool(g.get("breaker")),
         from_top=round(max(0.0, (state.get("all_time_peak") or start) - (state.get("equity") or start)) / (state.get("capital") or start) * 100, 2),
         hard=p.get("hard_stop_pct", 12.0), per_trade=p.get("risk_per_trade_pct"), mult=(state.get("brain") or {}).get("risk_mult"),
         paused=g.get("why") if g.get("paused") else None)
    desk("exec:" + kind, positions=[
        {"name": pp.get("option_name") or s, "pnl": round(((pp.get("last_price") or pp["entry"]) - pp["entry"]) * pp["qty"]
                                                             * (1 if pp.get("side", "long") == "long" else -1), 0),
         "entry": pp["entry"], "price": pp.get("last_price"), "since": pp["opened_at"]} for s, pp in state["positions"].items()],
        trades=day.get("trades", 0))
    for o in opened:
        say("exec", "BOUGHT %s at %.2f" % (o.get("option_name") or o.get("symbol"), o["entry"]), now, "go")
    for t in closed:
        say("exec", "CLOSED %s: %s, Rs %+.0f" % ((t.get("features") or {}).get("option", t["symbol"]), t["reason"], t["pnl"]),
            now, "go" if t["pnl"] > 0 else "stop")
    sh = state.get("shadow") or {}
    if sh.get("open") is not None:
        desk("audit:" + kind, open=len(sh["open"]), names=sorted(sh["open"])[:8], last=sh.get("last_bar") and fmt(sh["last_bar"]))
        say("audit:" + kind, "%s: %d virtual test trades are running, to see which strategy works today" % (kind, len(sh["open"])), now)


def ai(kind, model, ok, err, ans):
    what = {"plan": "wrote the day's plan", "event": "read a big headline or move", "check": "gave the final opinion on a trade", "carry": "decided on holding a trade overnight", "review": "reviewed the day's trades", "picks": "read the news on the Groww picks",
            "read": "wrote a reading note", "brief": "wrote the brief for the next session"}
    extra = next((ans[k] for k in ("summary", "reason", "headline", "topic") if (ans or {}).get(k)), "")
    say("ai", "%s %s%s" % (model, what.get(kind, kind) if ok else "did not answer", ": " + extra[:140] if ok else " for '%s' (%s)" % (kind, err)), None, None if ok else "stop")


# --- publishing -------------------------------------------------------------------------
def document(now, meter=None):
    return {"at": now.isoformat(timespec="seconds"), "feed": STATE["feed"][::-1], "desks": STATE["desks"], "charts": STATE["charts"],
            "meter": meter}


def restore(repo_dir, name="session.json", branch="live"):
    """Carries on from what the screen showed last (the feed, charts and desks). Never raises."""
    try:
        run = lambda *a: subprocess.run(["git", "-C", repo_dir] + list(a), capture_output=True, text=True, timeout=40, check=True).stdout
        run("fetch", "-q", "--depth=1", "origin", "refs/heads/" + branch)
        d = json.loads(run("show", "FETCH_HEAD:" + name))
        STATE.update(feed=(d.get("feed") or [])[::-1], desks=d.get("desks") or {}, charts=d.get("charts") or {})
        return True
    except Exception:
        return False


def push(repo_dir, name, doc, branch="live"):
    """Replaces one file on the live branch. True when it arrived. Never raises."""
    with _PUSHING:
        return _push(repo_dir, name, doc, branch)


def _push(repo_dir, name, doc, branch):
    fd, idx = tempfile.mkstemp()
    os.close(fd)
    os.unlink(idx)
    env = dict(os.environ, GIT_INDEX_FILE=idx, GIT_AUTHOR_NAME="algo-trade-bot", GIT_COMMITTER_NAME="algo-trade-bot",
               GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com",
               GIT_COMMITTER_EMAIL="41898282+github-actions[bot]@users.noreply.github.com")

    def git(*a, stdin=None):
        return subprocess.run(["git", "-C", repo_dir] + list(a), input=stdin, capture_output=True, text=True, env=env, timeout=40)
    try:
        ref = "refs/heads/" + branch
        for _ in range(3):
            old = ""
            if git("fetch", "-q", "--depth=1", "origin", ref).returncode == 0:
                old = git("rev-parse", "FETCH_HEAD").stdout.strip()
                git("read-tree", old)
            blob = git("hash-object", "-w", "--stdin", stdin=json.dumps(doc, separators=(",", ":"), default=str)).stdout.strip()
            git("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, name))
            off = git("hash-object", "-w", "--stdin", stdin=NO_DEPLOY).stdout.strip()
            git("update-index", "--add", "--cacheinfo", "100644,%s,dashboard/vercel.json" % off)
            sha = git("commit-tree", git("write-tree").stdout.strip(), "-m", "live").stdout.strip()
            if sha and git("push", "-q", "--force-with-lease=%s:%s" % (ref, old), "origin", "%s:%s" % (sha, ref)).returncode == 0:
                return True
        return False
    except Exception:
        return False
    finally:
        if os.path.exists(idx):
            os.unlink(idx)
