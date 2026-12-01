"""Market name -> adapter."""


def get_market(name, data_dir=None, **kw):
    import os
    if name == "india":
        from markets.india.market import IndiaMarket
        cache = os.path.join(data_dir, "india") if data_dir else None
        if cache:
            os.makedirs(cache, exist_ok=True)
        return IndiaMarket(cache_dir=cache, **kw)
    if name == "indexopt":
        from markets.indexopt.market import IndexOptionsMarket
        cache = os.path.join(data_dir, "indexopt") if data_dir else None
        if cache:
            os.makedirs(cache, exist_ok=True)
        return IndexOptionsMarket(cache_dir=cache, **kw)
    if name == "us":
        from markets.us.market import USMarket
        return USMarket(**kw)
    if name == "usopt":
        from markets.usopt.market import USOptionsMarket
        return USOptionsMarket(**kw)
    if name == "forex":
        from markets.forex.market import ForexMarket
        m = ForexMarket(**kw)
        if os.environ.get("FOREX_BROKER") == "mt5":
            from markets.forex.mt5_adapter import MT5DemoBroker
            b = MT5DemoBroker(m)
            b.connect()
            m.broker = b
        return m
    raise SystemExit("unknown market %r (india, indexopt, us, usopt, forex)" % name)


MARKETS = ("india", "indexopt", "us", "usopt", "forex")
