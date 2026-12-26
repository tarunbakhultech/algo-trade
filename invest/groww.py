"""Groww Trade API, standard library only (paths and headers as in Groww's own growwapi 1.5.0).

Reading (holdings, balance) works as soon as the keys are there. Orders are refused unless
config/invest.json says "live": true AND the environment has GROWW_LIVE=yes, and they leave
through GROWW_PROXY, the registered static IP. Nothing in the bot sends an order yet.

Secrets, only from the environment: GROWW_API_KEY and GROWW_TOTP_SECRET.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import time
import urllib.error
import urllib.request
import uuid

API = "https://api.groww.in/v1"


class GrowwError(Exception):
    pass


def totp(secret, at=None):
    key = base64.b32decode(secret.strip().replace(" ", "").upper() + "=" * (-len(secret.strip().replace(" ", "")) % 8))
    mac = hmac.new(key, struct.pack(">Q", int((time.time() if at is None else at) // 30)), hashlib.sha1).digest()
    i = mac[-1] & 15
    return "%06d" % ((struct.unpack(">I", mac[i:i + 4])[0] & 0x7FFFFFFF) % 1000000)


def reference(kind, day, symbol):
    """8-20 letters and digits. The same order on the same day always gets the same one, so a
    restarted bot cannot send it twice."""
    return "%s%s%s" % (kind, day.replace("-", "")[2:], hashlib.sha256(("%s%s%s" % (kind, day, symbol)).encode()).hexdigest()[:10])


class Groww:
    def __init__(self, live=False, opener=None):
        self.live = bool(live) and os.environ.get("GROWW_LIVE") == "yes"
        self.token = None
        self.open = opener or urllib.request.urlopen

    def _call(self, method, path, body=None, auth=None, order=False):
        h = {"x-request-id": str(uuid.uuid4()), "Authorization": "Bearer " + (auth or self.token or ""), "Content-Type": "application/json",
             "x-client-id": "growwapi", "x-client-platform": "growwapi-python-client", "x-client-platform-version": "1.5.0", "x-api-version": "1.0"}
        req = urllib.request.Request(API + path, method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
        go = self.open
        if order and os.environ.get("GROWW_PROXY"):
            go = urllib.request.build_opener(urllib.request.ProxyHandler({"https": os.environ["GROWW_PROXY"]})).open
        try:
            with go(req, timeout=15) as r:
                d = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise GrowwError("HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))
        if d.get("status") == "FAILURE":
            raise GrowwError("%s %s" % ((d.get("error") or {}).get("code"), (d.get("error") or {}).get("message")))
        return d.get("payload", d)

    def login(self):
        d = self._call("POST", "/token/api/access", {"key_type": "totp", "totp": totp(os.environ["GROWW_TOTP_SECRET"])}, auth=os.environ["GROWW_API_KEY"])
        self.token = d["token"]

    def holdings(self):
        return self._call("GET", "/holdings/user").get("holdings") or []

    def margin(self):
        return self._call("GET", "/margins/detail/user")

    def status(self, ref):
        return self._call("GET", "/order/status/reference/%s?segment=CASH" % ref)

    def _guard(self):
        if not self.live:
            raise GrowwError("real orders are switched off")

    def order(self, side, symbol, qty, limit, ref, mtf=False):
        self._guard()
        return self._call("POST", "/order/create", {
            "trading_symbol": symbol, "quantity": int(qty), "price": round(limit, 2), "trigger_price": None, "validity": "DAY", "exchange": "NSE",
            "segment": "CASH", "product": "MTF" if mtf else "CNC", "order_type": "LIMIT", "transaction_type": side, "order_reference_id": ref}, order=True)

    def stop_loss(self, symbol, qty, trigger, ref, mtf=False):
        """A GTT that rests at Groww and sells when the price falls to the trigger."""
        self._guard()
        return self._call("POST", "/order-advance/create", {
            "smart_order_type": "GTT", "reference_id": ref, "segment": "CASH", "trading_symbol": symbol, "quantity": int(qty),
            "trigger_price": "%.2f" % trigger, "trigger_direction": "DOWN", "product_type": "MTF" if mtf else "CNC", "exchange": "NSE", "duration": "DAY",
            "order": {"order_type": "MARKET", "transaction_type": "SELL"}}, order=True)
