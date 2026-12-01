"""US index options (SPY / QQQ), PAPER only.

The US twin of markets/indexopt: bullish on SPY/QQQ -> buy the ATM call,
bearish -> buy the ATM put, next-day expiry (SPY and QQQ list one every
trading day; same-day 0DTE is skipped on purpose). Index candles and VIX come
from Yahoo; there is no free live option quote feed here, so premiums are
modelled with Black-Scholes using ^VIX as the volatility (x iv_x for QQQ).
Fills are simulated with a bid/ask cost and the US regulatory fees
(commission-free broker such as Alpaca). No orders are ever sent.
"""

from __future__ import annotations

from markets.us.market import USMarket


class USOptionsMarket(USMarket):
    name = "usopt"
    slippage_bps = 40.0          # ~0.4% of premium each way on ATM SPY/QQQ (spread is 1-3 cents)
    options_engine = True

    def __init__(self, config=None, use_alpaca=False):
        super().__init__(config, use_alpaca=False)
        self.underlyings = self.config["underlyings"]
        self.holidays = set(self.config.get("holidays", []))

    def spread(self, symbol, price):
        return 0.0

    def fees(self, side, qty, price, symbol=None):
        """Per contract (100 shares): OCC ~$0.02 + options regulatory fee ~$0.02,
        and on sells the SEC fee and FINRA TAF. No commission (Alpaca-style)."""
        contracts = qty / 100.0
        f = contracts * 0.04
        if side == "sell":
            f += qty * price * 0.0000278 + contracts * 0.00279
        return f

    def fill_price(self, symbol, action, ref):
        adj = max(0.01, ref * self.slippage_bps / 1e4)
        return ref + adj if action == "buy" else max(0.01, ref - adj)
