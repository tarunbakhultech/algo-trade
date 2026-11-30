"""OPTIONAL MetaTrader 5 DEMO adapter (not wired in by default).

Why it is optional: the official `MetaTrader5` Python package only runs on
Windows with the MT5 terminal installed and logged in, so it cannot run on
the free Linux GitHub Actions runners. Use it later from a Windows PC or a
Windows VPS with a free MetaQuotes-Demo (or any broker's demo) account.

Safety: `connect()` refuses any account whose trade mode is not DEMO.

Usage on Windows (after `pip install MetaTrader5`):
    set MT5_LOGIN=12345678
    set MT5_PASSWORD=...
    set MT5_SERVER=MetaQuotes-Demo
    python scripts/run.py forex --broker mt5
"""

from __future__ import annotations

import os


class MT5DemoBroker:
    manages_exits = True
    name = "mt5-demo"

    def __init__(self, market):
        self.market = market
        try:
            import MetaTrader5 as mt5  # type: ignore
        except ImportError as e:
            raise RuntimeError("MetaTrader5 package not installed (Windows only): pip install MetaTrader5") from e
        self.mt5 = mt5

    def connect(self):
        mt5 = self.mt5
        ok = mt5.initialize(login=int(os.environ["MT5_LOGIN"]), password=os.environ["MT5_PASSWORD"],
                            server=os.environ.get("MT5_SERVER", "MetaQuotes-Demo"))
        if not ok:
            raise RuntimeError("MT5 initialize failed: %s" % (mt5.last_error(),))
        info = mt5.account_info()
        if info is None or info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            mt5.shutdown()
            raise RuntimeError("refusing: MT5 account is not a DEMO account")
        return info

    @staticmethod
    def mt5_symbol(symbol):
        return symbol.replace("=X", "")

    def open(self, symbol, side, qty, ref_price, stop, target):
        mt5 = self.mt5
        s = self.mt5_symbol(symbol)
        mt5.symbol_select(s, True)
        tick = mt5.symbol_info_tick(s)
        buy = side == "long"
        req = {
            "action": mt5.TRADE_ACTION_DEAL, "symbol": s, "volume": round(qty / 100000.0, 2),
            "type": mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL,
            "price": tick.ask if buy else tick.bid, "sl": stop, "tp": target, "deviation": 20,
            "magic": 20261130, "comment": "algo-trade paper", "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        r = mt5.order_send(req)
        if r is None or r.retcode != mt5.TRADE_RETCODE_DONE:
            print("[mt5] order failed: %s" % (r,))
            return None
        return {"price": r.price, "fees": 0.0, "id": str(r.order)}

    def sync(self, pos):
        mt5 = self.mt5
        open_pos = mt5.positions_get(symbol=self.mt5_symbol(pos["symbol"])) or []
        if any(p.magic == 20261130 for p in open_pos):
            return None
        deals = mt5.history_deals_get(position=int(pos["broker_order_id"])) or []
        if not deals:
            return None
        last = deals[-1]
        reason = "target" if last.reason == mt5.DEAL_REASON_TP else "stop" if last.reason == mt5.DEAL_REASON_SL else "other"
        return {"price": last.price, "reason": reason, "fees": -(last.commission + last.swap)}

    def close(self, pos, ref_price):
        mt5 = self.mt5
        s = self.mt5_symbol(pos["symbol"])
        for p in mt5.positions_get(symbol=s) or []:
            if p.magic != 20261130:
                continue
            tick = mt5.symbol_info_tick(s)
            buy_back = p.type == mt5.POSITION_TYPE_SELL
            r = mt5.order_send({
                "action": mt5.TRADE_ACTION_DEAL, "symbol": s, "volume": p.volume, "position": p.ticket,
                "type": mt5.ORDER_TYPE_BUY if buy_back else mt5.ORDER_TYPE_SELL,
                "price": tick.ask if buy_back else tick.bid, "deviation": 20, "magic": 20261130,
                "type_filling": mt5.ORDER_FILLING_IOC,
            })
            if r is not None and r.retcode == mt5.TRADE_RETCODE_DONE:
                return {"price": r.price, "fees": 0.0}
        return {"price": ref_price, "fees": 0.0}
