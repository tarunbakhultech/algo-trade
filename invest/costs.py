"""What Groww charges for delivery and MTF (groww.in/pricing/stocks, read on 26 Dec 2026)."""

GST = 0.18
MTF_YEAR = 0.1495          # interest a year on the borrowed part
PLEDGE = 20 * (1 + GST)    # per pledge and per unpledge (MTF shares are pledged)


def charge(side, value, mtf=False):
    """Rupees for one executed order."""
    brokerage = value * 0.001 if mtf else max(5.0, min(20.0, value * 0.001))
    exchange = value * 0.0000317
    dp = 20.0 if side == "sell" and value >= 100 else 0.0
    out = brokerage + exchange + dp + GST * (brokerage + exchange + dp)
    out += value * 0.001                                 # STT, both sides
    out += value * 0.00015 if side == "buy" else 0.0     # stamp duty
    return out + (PLEDGE if mtf else 0.0)


def interest(borrowed, days=1):
    return max(0.0, borrowed) * MTF_YEAR / 365 * days


def round_trip_pct(value, mtf=False):
    return (charge("buy", value, mtf) + charge("sell", value, mtf)) / value * 100
