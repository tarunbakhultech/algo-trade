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
    raise SystemExit("unknown market %r (india, indexopt)" % name)


MARKETS = ("india", "indexopt")
