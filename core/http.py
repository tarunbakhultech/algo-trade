"""Small urllib wrapper: JSON in/out, retries on 429/5xx, never logs headers
(they carry API keys)."""

from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) algo-trade-paper/1.0"


class HTTPError(Exception):
    def __init__(self, status, body, url):
        super().__init__("HTTP %s from %s: %s" % (status, url.split("?")[0], body[:300]))
        self.status = status
        self.body = body


def request(method, url, headers=None, body=None, retries=3, timeout=25, raw=False):
    h = {"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = r.read()
                if r.headers.get("Content-Encoding") == "gzip" or payload[:2] == b"\x1f\x8b":
                    payload = gzip.decompress(payload)
                if raw:
                    return payload
                return json.loads(payload) if payload.strip() else None
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            last = HTTPError(e.code, txt, url)
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise last
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise last


def get(url, headers=None, **kw):
    return request("GET", url, headers, **kw)


def pmap(fn, items, workers=8):
    """Runs fn(item) for every item in parallel threads (network calls), keeps order.
    Returns [(item, result_or_exception)]."""
    from concurrent.futures import ThreadPoolExecutor
    items = list(items)
    if not items:
        return []

    def safe(x):
        try:
            return fn(x)
        except Exception as e:  # handed back, the caller decides
            return e
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as ex:
        return list(zip(items, ex.map(safe, items)))
