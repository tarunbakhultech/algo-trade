"""One guarded door to the Claude API: every call goes through ask().

* key only from the environment (ANTHROPIC_API_KEY, a GitHub Actions secret);
* hard caps BEFORE each call: calls per day (total and per kind) and a monthly
  budget, counting the worst case of the call that is about to be made;
* every attempt is written to a usage log (tokens, cost, result), which feeds
  the dashboard's credit meter;
* never raises: on any problem it returns (None, why) and the caller carries on
  with the normal rules.

Two writers share the caps without sharing a file (git would conflict): the live
session writes usage-live.jsonl, the after-close job usage-nightly.jsonl.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os

from .market import ROOT
from .store import Store

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
WRITERS = ("live", "nightly")
MAX_TOKENS = {"plan": 6000, "event": 2000, "check": 4000, "review": 9000}
EFFORT = {"plan": "medium", "event": "low", "check": "low", "review": "medium"}
SMALL = ("event",)


def config():
    try:
        with open(os.path.join(ROOT, "config", "claude.json")) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {"enabled": False}


def folder(data_dir):
    return Store(data_dir, "claude")


def usage_rows(data_dir):
    st = folder(data_dir)
    rows = []
    for w in WRITERS:
        rows += [dict(r, writer=w) for r in st.read_lines("usage-%s.jsonl" % w)]
    return sorted(rows, key=lambda r: r["t"])


def _local(iso):
    return dt.datetime.fromisoformat(iso).astimezone(IST)


def meter(data_dir, now, cfg=None):
    """Credit meter: calls and spend today / this month, and whether the brain is awake."""
    cfg = cfg or config()
    now = now.astimezone(IST)
    rows = usage_rows(data_dir)
    today = [r for r in rows if _local(r["t"]).date() == now.date()]
    month = [r for r in rows if _local(r["t"]).strftime("%Y-%m") == now.strftime("%Y-%m")]
    fx = cfg.get("inr_per_usd", 93)
    caps = cfg.get("daily_calls", {})
    usd_m = sum(r.get("usd", 0) for r in month)
    kinds = {}
    for r in today:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    out = {"calls_today": len(today), "calls_cap": sum(caps.values()), "kinds_today": kinds,
           "inr_today": round(sum(r.get("usd", 0) for r in today) * fx, 2), "inr_month": round(usd_m * fx, 2),
           "budget_inr": cfg.get("monthly_budget_inr", 0), "calls_month": len(month),
           "errors_today": sum(1 for r in today if not r.get("ok")),
           "last_error": next((r.get("err") for r in reversed(today) if not r.get("ok")), None)}
    # only a job that holds the key can say so; others show what the last call told us
    if not cfg.get("enabled"):
        out["status"] = "off"
    elif not has_key():
        out["status"] = "no_key"
    elif not importlib.util.find_spec("anthropic"):
        out["status"] = "sdk_missing"
    elif usd_m * fx >= cfg.get("monthly_budget_inr", 0):
        out["status"] = "budget_used"
    elif len(today) >= out["calls_cap"]:
        out["status"] = "cap_hit"
    elif _blocked(rows, now):
        out["status"] = "key_or_credit_problem"
    else:
        out["status"] = "on"
    return out


def has_key():
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


def _blocked(rows, now):
    """After a rejected key or empty credit, wait an hour instead of burning calls."""
    last = rows[-1] if rows else None
    return bool(last and last.get("err") in ("key rejected", "no credit")
                and (now - dt.datetime.fromisoformat(last["t"])).total_seconds() < 3600)


def cost_usd(cfg, model, tin, tout, cread=0, cwrite=0):
    pr = cfg["usd_per_mtok"][model]
    return (tin * pr["in"] + tout * pr["out"] + cread * pr["cache_read"] + cwrite * pr["cache_write"]) / 1e6


def allowed(data_dir, kind, writer, now, cfg, worst_usd):
    """None when the call may go out, else why not."""
    if not cfg.get("enabled"):
        return "Claude is switched off"
    if not has_key():
        return "no API key yet"
    rows = usage_rows(data_dir)
    ist = now.astimezone(IST)
    today = [r for r in rows if _local(r["t"]).date() == ist.date()]
    if sum(1 for r in today if r["writer"] == writer) >= cfg["daily_calls"].get(writer, 0):
        return "daily call cap reached"
    if sum(1 for r in today if r["kind"] == kind) >= cfg["daily_calls_by_kind"].get(kind, 0):
        return "daily cap for '%s' calls reached" % kind
    spent = sum(r.get("usd", 0) for r in rows if _local(r["t"]).strftime("%Y-%m") == ist.strftime("%Y-%m"))
    if (spent + worst_usd) * cfg["inr_per_usd"] > cfg["monthly_budget_inr"]:
        return "monthly budget used up"
    if _blocked(rows, now):
        return "API key or credit problem, retrying within the hour"
    return None


def _client(cfg):
    import anthropic
    # no SDK retries: each attempt can cost money, and the caps count attempts
    return anthropic.Anthropic(timeout=float(cfg.get("timeout_s", 45)), max_retries=0)


def _error_name(e):
    import anthropic
    if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return "key rejected"
    if isinstance(e, anthropic.RateLimitError):
        return "rate limited"
    if isinstance(e, anthropic.APIStatusError):
        return "no credit" if "credit balance" in str(e).lower() else "HTTP %s" % e.status_code
    if isinstance(e, anthropic.APITimeoutError):
        return "timeout"
    if isinstance(e, anthropic.APIConnectionError):
        return "network"
    return type(e).__name__


def ask(data_dir, kind, system, payload, schema, now, writer="live", cfg=None, client=None, log=print):
    """(answer dict, None) or (None, why). `payload` is sent as compact JSON."""
    cfg = cfg or config()
    if not cfg.get("enabled"):
        return None, "Claude is switched off"
    model = cfg["models"]["small" if kind in SMALL else "big"]
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
    # worst case: ~2.5 characters per token in, the full output allowance out
    est_in = (len(system) + len(body) + len(json.dumps(schema))) / 2.5
    worst = cost_usd(cfg, model, 0, MAX_TOKENS[kind], 0, est_in)
    why = allowed(data_dir, kind, writer, now, cfg, worst)
    if why:
        return None, why
    row = {"t": now.astimezone(dt.timezone.utc).isoformat(), "kind": kind, "model": model, "ok": False, "usd": 0.0}
    out = err = None
    try:
        client = client or _client(cfg)
        r = client.messages.create(
            model=model, max_tokens=MAX_TOKENS[kind],
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": body}],
            output_config={"effort": EFFORT[kind], "format": {"type": "json_schema", "schema": schema}},
        )
        u = r.usage
        cr, cw = u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
        row.update({"in": u.input_tokens, "out": u.output_tokens, "cache_read": cr, "cache_write": cw,
                    "usd": round(cost_usd(cfg, model, u.input_tokens, u.output_tokens, cr, cw), 6)})
        if r.stop_reason != "end_turn":
            err = "stopped: %s" % r.stop_reason
        else:
            out = json.loads(next(b.text for b in r.content if b.type == "text"))
            row["ok"] = True
    except ImportError:
        return None, "anthropic package not installed"  # nothing was sent
    except Exception as e:  # the brain is optional; trading must go on
        err = _error_name(e)
        if err in ("timeout", "network"):
            row["usd"] = round(worst, 6)  # may have been billed: count the worst case
    if err:
        row["err"] = err
        log("[claude] %s failed: %s" % (kind, err))
    folder(data_dir).append("usage-%s.jsonl" % writer, row)
    return out, err
