"""News monitor (free Google News RSS headlines, no key needed).

Every ~10 minutes the bot pulls the latest headlines for its market and tags
them with simple keyword rules: HIGH-IMPACT (central bank, inflation data,
war, crash, circuit, budget...) and bullish / bearish words. It is a headline
scanner, not an AI that understands the news. Use:
* a high-impact headline in the last news_pause_min minutes -> no NEW entries
  (wild spikes after news hit stops for nothing);
* the headlines and tags are shown on the dashboard.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

QUERIES = {
    "india": "Nifty OR Sensex OR \"stock market India\" when:1d",
    "indexopt": "Nifty OR \"Bank Nifty\" OR Sensex when:1d",
    "us": "\"stock market\" OR \"S&P 500\" OR Nasdaq OR Fed when:1d",
    "usopt": "\"S&P 500\" OR Nasdaq OR Fed when:1d",
    "forex": "dollar OR forex OR \"Federal Reserve\" OR ECB when:1d",
}
HIGH = ["rbi", "repo rate", "fed ", "fomc", "federal reserve", "powell", "ecb", "rate cut", "rate hike", "inflation",
        "cpi", "jobs report", "payrolls", "gdp", "budget", "war", "attack", "crash", "circuit", "halt", "tariff",
        "sanction", "emergency", "election result", "default"]
BULL = ["rally", "surge", "jump", "soar", "record high", "gain", "rebound", "bull", "rate cut", "beat"]
BEAR = ["fall", "plunge", "slump", "crash", "drop", "tumble", "sell-off", "selloff", "bear", "fear", "miss", "war"]


def fetch(market_name, limit=15, timeout=8):
    q = QUERIES.get(market_name, QUERIES["india"])
    hl = "en-IN&gl=IN&ceid=IN:en" if market_name in ("india", "indexopt") else "en-US&gl=US&ceid=US:en"
    url = "https://news.google.com/rss/search?q=%s&hl=%s" % (urllib.parse.quote(q), hl)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (paper-trading-bot)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        root = ET.fromstring(r.read())
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        try:
            t = email.utils.parsedate_to_datetime(it.findtext("pubDate")).astimezone(dt.timezone.utc)
        except Exception:
            continue
        out.append(tag({"title": title, "t": t.isoformat(), "source": (it.findtext("source") or "").strip()}))
    out.sort(key=lambda x: x["t"], reverse=True)
    return out[:limit]


def tag(item):
    low = " " + item["title"].lower() + " "
    item["high"] = any(k in low for k in HIGH)
    b = sum(1 for k in BULL if re.search(r"\b" + re.escape(k), low))
    s = sum(1 for k in BEAR if re.search(r"\b" + re.escape(k), low))
    item["tone"] = "bullish" if b > s else "bearish" if s > b else "neutral"
    return item


def refresh(market, state, now, p, log=print):
    """Updates state["news"] at most every news_every_min minutes. Never raises."""
    n = state.get("news") or {}
    if n.get("at") and (now - dt.datetime.fromisoformat(n["at"])).total_seconds() < p.get("news_every_min", 10) * 60:
        return n
    try:
        items = fetch(market.name)
        n = {"at": now.isoformat(), "items": items, "ok": True}
    except Exception as e:
        n = dict(n, at=now.isoformat(), ok=False, error=str(e)[:120])
    state["news"] = n
    return n


def shock(state, now, p):
    """High-impact headline in the last news_pause_min minutes -> its title, else None."""
    n = state.get("news") or {}
    for it in n.get("items") or []:
        if not it.get("high"):
            continue
        age = (now - dt.datetime.fromisoformat(it["t"])).total_seconds() / 60
        if 0 <= age <= p.get("news_pause_min", 20):
            return it["title"]
    return None
