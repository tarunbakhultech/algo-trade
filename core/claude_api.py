"""One guarded door to the AI: every call goes through ask().

Two providers, picked on every call by which key is in the environment:
  ANTHROPIC_API_KEY -> Claude (paid, preferred);
  GEMINI_API_KEY    -> Gemini (free tier), also while Claude's key or credit has a problem.

* keys only from the environment (GitHub Actions secrets);
* hard caps BEFORE each call: calls per day (total and per kind) and a monthly
  budget, counting the worst case of the call that is about to be made;
* every attempt is written to a usage log (tokens, cost, result), which feeds
  the dashboard's credit meter;
* never raises: on any problem it returns (None, why) and the caller carries on
  with the normal rules.

The writers share the caps without sharing a file (git would conflict): the live session
writes usage-live.jsonl, the after-close job usage-nightly.jsonl, the investor usage-invest.jsonl,
the night desk usage-desk.jsonl.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import time
import urllib.error
import urllib.request

from .market import ROOT
from .store import Store

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
WRITERS = ("live", "nightly", "invest", "desk")
MAX_TOKENS = {"plan": 6000, "event": 2000, "check": 4000, "carry": 3000, "review": 9000, "picks": 6000, "read": 3000, "brief": 5000}
EFFORT = {"plan": "medium", "event": "low", "check": "low", "carry": "low", "review": "medium", "picks": "medium", "read": "low", "brief": "medium"}
SMALL = ("event", "read")
PATIENT = ("plan", "review", "brief")  # no trade waits for these: after a timeout the next model is asked too
SPARE = ("read",)      # only the last Gemini model, so reading never eats the free calls that trading needs
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
KEYS = {"claude": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}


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
    elif provider(rows, now) == "claude" and not importlib.util.find_spec("anthropic"):
        out["status"] = "sdk_missing"
    elif usd_m * fx >= cfg.get("monthly_budget_inr", 0) and not _key("gemini"):
        out["status"] = "budget_used"
    elif len(today) >= out["calls_cap"]:
        out["status"] = "cap_hit"
    elif _blocked(rows, now, provider(rows, now)):
        out["status"] = "key_or_credit_problem"
    else:
        out["status"] = "on"
    out["alert"] = gemini_alert(rows, now, cfg)
    out["provider"] = {"claude": "Claude", "gemini": "Gemini"}.get(provider(rows, now, cfg))
    return out


def gemini_alert(rows, now, cfg=None):
    """Set when Gemini is the brain in use and stopped answering: its key was rejected, or its last
    three calls (within a day) all failed. The dashboard then asks the owner to switch to Claude."""
    if provider(rows, now, cfg) != "gemini":
        return None
    # reading runs on the small spare model: only a dead key there says anything about the brain
    last = [r for r in rows if _who(r) == "gemini" and (r["kind"] not in SPARE or r.get("err") == "key rejected") and (now - dt.datetime.fromisoformat(r["t"])).total_seconds() < 86400][-3:]
    if last and not last[-1].get("ok") and (last[-1].get("err") == "key rejected" or len(last) == 3 and not any(r.get("ok") for r in last)):
        return {"why": last[-1].get("err"), "at": last[-1]["t"], "since": last[0]["t"]}
    return None


def _key(who):
    return os.environ.get(KEYS[who], "").strip()


def has_key():
    return bool(_key("claude") or _key("gemini"))


def _who(row):
    return "gemini" if row.get("model", "").startswith("gemini") else "claude"


def provider(rows, now, cfg=None):
    """Claude when its key works and the monthly budget lasts, else Gemini, else None."""
    if _key("claude") and not (_key("gemini") and (_blocked(rows, now, "claude") or _budget_gone(rows, now, cfg or config()))):
        return "claude"
    return "gemini" if _key("gemini") else None


def _month_usd(rows, now):
    m = now.astimezone(IST).strftime("%Y-%m")
    return sum(r.get("usd", 0) for r in rows if _local(r["t"]).strftime("%Y-%m") == m)


def _budget_gone(rows, now, cfg):
    return _month_usd(rows, now) * cfg.get("inr_per_usd", 93) >= cfg.get("monthly_budget_inr", 0) * 0.95


def _blocked(rows, now, who):
    """After a rejected key or empty credit, wait an hour instead of burning calls."""
    last = next((r for r in reversed(rows) if _who(r) == who), None)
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
    who = provider(rows, now, cfg)
    if who == "claude" and (_month_usd(rows, now) + worst_usd) * cfg["inr_per_usd"] > cfg["monthly_budget_inr"]:
        return "monthly budget used up"
    if _blocked(rows, now, who):
        return "API key or credit problem, retrying within the hour"
    return None


def _timeout(cfg, kind):
    """Seconds to wait. Evening jobs may wait longer than the live loop."""
    return float((cfg.get("timeout_by_kind") or {}).get(kind) or cfg.get("timeout_s", 45))


def _client(cfg, kind=None):
    import anthropic
    # no SDK retries: each attempt can cost money, and the caps count attempts
    return anthropic.Anthropic(timeout=_timeout(cfg, kind), max_retries=0)


class GeminiError(Exception):
    pass


def _gemini(cfg, kind, system, body, schema):
    """(answer, tokens in, tokens out, model). Tries the next model when one is gone or busy."""
    err = None
    models = cfg["gemini"]["models"]
    for n, model in enumerate([models[-1]] * 3 if kind in SPARE else models):
        if n and kind in SPARE:
            time.sleep(20 * n)      # nobody is waiting for it: let a busy model recover
        req = urllib.request.Request(GEMINI_URL % model, method="POST", headers={
            "x-goog-api-key": _key("gemini"), "Content-Type": "application/json"}, data=json.dumps({
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": body}]}],
                "generationConfig": {"maxOutputTokens": MAX_TOKENS[kind] * 2,  # its thinking counts too
                                     "thinkingConfig": {"thinkingLevel": EFFORT[kind]},
                                     "responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": schema}}}}).encode())
        try:
            with urllib.request.urlopen(req, timeout=_timeout(cfg, kind)) as r:
                d = json.loads(r.read())
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            if e.code in (401, 403) or "API_KEY_INVALID" in txt:
                raise GeminiError("key rejected")
            err = "rate limited" if e.code == 429 else "HTTP %s" % e.code
            if e.code in (404, 429, 500, 503):
                continue
            raise GeminiError(err)
        except (TimeoutError, urllib.error.URLError) as e:
            err = "timeout" if isinstance(e, TimeoutError) or isinstance(e.reason, TimeoutError) else "network"
            if kind in PATIENT:
                continue
            raise GeminiError(err)
        c = (d.get("candidates") or [{}])[0]
        if c.get("finishReason") != "STOP":
            raise GeminiError("stopped: %s" % (c.get("finishReason") or (d.get("promptFeedback") or {}).get("blockReason")))
        out = json.loads("".join(p.get("text", "") for p in c["content"]["parts"] if not p.get("thought")))
        if not fits(out, schema):
            print("[gemini] %s sent %s" % (model, {k: type(v).__name__ for k, v in out.items()} if isinstance(out, dict) else type(out).__name__))
            raise GeminiError("answer did not match the form")
        u = d.get("usageMetadata") or {}
        return out, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0), model
    raise GeminiError(err or "no model")


def fits(x, schema):
    """Small check of an answer against our own schemas (types, enums, required fields)."""
    t = schema.get("type")
    if "enum" in schema and x not in schema["enum"]:
        return False
    if t == "object":
        return isinstance(x, dict) and all(k in x for k in schema.get("required", [])) and all(
            fits(x[k], s) for k, s in schema.get("properties", {}).items() if k in x)
    if t == "array":
        return isinstance(x, list) and all(fits(v, schema.get("items", {})) for v in x)
    if t in ("integer", "number"):
        return isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) < 1e9
    if t == "boolean":
        return isinstance(x, bool)
    return not t or isinstance(x, str)


def _error_name(e):
    if isinstance(e, GeminiError):
        return str(e)
    try:
        import anthropic
    except ImportError:
        return type(e).__name__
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
    if client is None and provider(usage_rows(data_dir), now, cfg) == "gemini":
        row = {"t": now.astimezone(dt.timezone.utc).isoformat(), "kind": kind, "model": cfg["gemini"]["models"][-1 if kind in SPARE else 0], "ok": False, "usd": 0.0}
        out = err = None
        try:
            out, row["in"], row["out"], row["model"] = _gemini(cfg, kind, system, body, schema)
            row["ok"] = True
        except Exception as e:  # the brain is optional; trading must go on
            err = row["err"] = _error_name(e)
            log("[gemini] %s failed: %s" % (kind, err))
        folder(data_dir).append("usage-%s.jsonl" % writer, row)
        from . import live
        live.ai(kind, row["model"], row["ok"], err, out)
        return out, err
    row = {"t": now.astimezone(dt.timezone.utc).isoformat(), "kind": kind, "model": model, "ok": False, "usd": 0.0}
    out = err = None
    try:
        client = client or _client(cfg, kind)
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
    from . import live
    live.ai(kind, row["model"], row["ok"], err, out)
    return out, err
