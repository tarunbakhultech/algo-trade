import datetime as dt
import math
import os
import re
import subprocess
import tempfile
import unittest

from helpers import FakeMarket, day_bars, history, UTC
from core import backtest, engine, learn
from core.bars import Bar, resample
from core.exits import step_exit
from core.risk import allow_entry, position_size
from core.store import Store
from core.strategy import find_signal, merged
from core.timemachine import p_target_first

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = dt.date(2026, 11, 24)  # a Tuesday
OPEN = dt.datetime(2026, 11, 24, 14, 30, tzinfo=UTC)
CLOSE = dt.datetime(2026, 11, 24, 21, 0, tzinfo=UTC)


class Strategy(unittest.TestCase):
    def test_orb_long_triggers_on_first_close_above_range(self):
        p = merged({"require_trend": False})
        bars = day_bars(DAY)
        hist = history([DAY - dt.timedelta(days=1)])
        sig = None
        for i in range(2, 12):
            s = find_signal("AAA", bars[:i + 1], hist, p, OPEN, CLOSE, UTC)
            if s:
                sig = (i, s)
                break
        self.assertIsNotNone(sig)
        i, s = sig
        self.assertEqual(i, 6)
        self.assertEqual(s["side"], "long")
        self.assertLess(s["stop"], s["entry"])
        self.assertAlmostEqual(s["target"] - s["entry"], 2 * (s["entry"] - s["stop"]), places=6)
        self.assertGreaterEqual(s["features"]["vol_x"], 1.2)

    def test_no_signal_inside_first_minutes_or_blocked(self):
        p = merged({"require_trend": False, "no_entries_first_min": 60})
        bars = day_bars(DAY)
        self.assertIsNone(find_signal("AAA", bars[:7], [], p, OPEN, CLOSE, UTC))
        p = merged({"require_trend": False, "blocked_symbols": ["AAA"]})
        self.assertIsNone(find_signal("AAA", bars[:7], [], p, OPEN, CLOSE, UTC))

    def test_volume_filter(self):
        p = merged({"require_trend": False, "min_volume_x": 10})
        self.assertIsNone(find_signal("AAA", day_bars(DAY)[:7], [], p, OPEN, CLOSE, UTC))

    def test_breakout_short(self):
        p = merged({"setup": "breakout", "allow_short": True, "require_trend": False, "breakout_lookback": 5,
                    "no_entries_first_min": 0, "min_volume_x": 0})
        t0 = OPEN
        bars = [Bar(t0 + dt.timedelta(minutes=5 * i), 100, 100.2, 99.8, 100, 0) for i in range(8)]
        bars.append(Bar(t0 + dt.timedelta(minutes=40), 100, 100, 98.9, 99.0, 0))
        s = find_signal("X", bars, [], p, OPEN, CLOSE, UTC)
        self.assertEqual(s["side"], "short")
        self.assertGreater(s["stop"], s["entry"])


class Exits(unittest.TestCase):
    def pos(self, side="long"):
        return {"side": side, "entry": 100, "stop": 99, "initial_stop": 99, "target": 102,
                "opened_at": OPEN.isoformat()} if side == "long" else \
            {"side": side, "entry": 100, "stop": 101, "initial_stop": 101, "target": 98, "opened_at": OPEN.isoformat()}

    def test_stop_first_when_both_touched(self):
        p = merged({})
        b = Bar(OPEN + dt.timedelta(minutes=30), 100, 103, 98, 101)
        self.assertEqual(step_exit(self.pos(), b, p, 1, CLOSE), (99, "stop"))

    def test_gap_through_stop_fills_at_open(self):
        p = merged({})
        b = Bar(OPEN + dt.timedelta(minutes=30), 98.5, 99, 98, 98.7)
        self.assertEqual(step_exit(self.pos(), b, p, 1, CLOSE), (98.5, "stop"))

    def test_target_and_short(self):
        p = merged({})
        self.assertEqual(step_exit(self.pos(), Bar(OPEN, 100, 102.5, 99.5, 102), p, 1, CLOSE), (102, "target"))
        self.assertEqual(step_exit(self.pos("short"), Bar(OPEN, 100, 100.5, 97.5, 98), p, 1, CLOSE), (98, "target"))

    def test_eod_flatten(self):
        p = merged({"flatten_last_min": 10})
        b = Bar(CLOSE - dt.timedelta(minutes=15), 100, 100.5, 99.5, 100.2)
        self.assertEqual(step_exit(self.pos(), b, p, 1, CLOSE), (100.2, "eod"))

    def test_trailing_moves_stop_up_only(self):
        p = merged({"trail_atr": 1.0, "trail_start_r": 1.0})
        pos = self.pos()
        step_exit(pos, Bar(OPEN, 100, 101.5, 100, 101.4), p, 0.5, CLOSE)
        self.assertAlmostEqual(pos["stop"], 100.9)
        step_exit(pos, Bar(OPEN, 101.4, 101.5, 101.1, 101.2), p, 0.5, CLOSE)
        self.assertAlmostEqual(pos["stop"], 100.9)


class Risk(unittest.TestCase):
    def test_size_by_risk_and_caps(self):
        p = merged({"risk_per_trade_pct": 1, "max_position_pct": 50})
        self.assertEqual(position_size(100000, 100000, 100, 99, p), 500)  # 1000 risk / 1 per share, cap 500
        p = merged({"risk_per_trade_pct": 0.5, "max_position_pct": 100})
        self.assertEqual(position_size(100000, 100000, 100, 99, p), 500)
        self.assertEqual(position_size(100000, 1000, 100, 99, p), 9)  # cash limited
        p = merged({"risk_per_trade_pct": 0.5, "leverage": 20, "max_position_pct": 100})
        self.assertEqual(position_size(10000, 10000, 1.1, 1.099, p, lot=1000, min_qty=1000), 50000)

    def test_limits(self):
        p = merged({"max_open_positions": 1})
        st = {"positions": {"B": {}}, "day": {"traded_symbols": [], "trades": 1}}
        self.assertEqual(allow_entry(st, "A", p), (False, "max open positions"))
        st = {"positions": {}, "day": {"traded_symbols": ["A"], "trades": 1}}
        self.assertFalse(allow_entry(st, "A", p)[0])
        st = {"positions": {}, "day": {"traded_symbols": [], "trades": 0, "halted": "daily loss limit"}}
        self.assertFalse(allow_entry(st, "A", p)[0])


class EngineDay(unittest.TestCase):
    def test_full_session_ticks_make_one_trade_and_summary(self):
        days = [DAY - dt.timedelta(days=k) for k in (6, 5, 2, 1)]
        bars = history(days) + day_bars(DAY, trend=0.12)
        m = FakeMarket({"AAA": bars}, {"require_trend": False})
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "fake")
            t = OPEN
            logs = []
            while t <= CLOSE + dt.timedelta(minutes=5):
                engine.tick(m, store, t, log=logs.append)
                t += dt.timedelta(minutes=15)  # coarse wake-ups, exits still walk every bar
            trades = store.read_lines("trades.jsonl")
            self.assertEqual(len(trades), 1, logs)
            tr = trades[0]
            self.assertEqual(tr["reason"], "target")
            self.assertGreater(tr["pnl"], 0)
            self.assertIn("vol_x", tr["features"])
            s = store.read_json("summary.json")
            self.assertEqual(s["stats"]["trades"], 1)
            self.assertEqual(s["open_positions"], [])
            st = store.read_json("state.json")
            self.assertAlmostEqual(st["balance"], 100000 + tr["pnl"], places=2)

    def test_no_entry_on_stale_bars(self):
        bars = day_bars(DAY)[:7]
        m = FakeMarket({"AAA": bars}, {"require_trend": False})
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "fake")
            engine.tick(m, store, OPEN + dt.timedelta(hours=3), log=lambda *_: None)
            self.assertEqual(store.read_json("state.json")["positions"], {})


class BacktestAndLearn(unittest.TestCase):
    def days(self, n):
        out, d = [], DAY
        while len(out) < n:
            if d.weekday() < 5:
                out.append(d)
            d -= dt.timedelta(days=1)
        return out[::-1]

    def test_backtest_matches_engine_rules(self):
        ds = self.days(10)
        bars = {"AAA": history(ds, trend=0.1, breakout_at=6), "BBB": history(ds, trend=-0.1, base=50, breakout_at=6)}
        m = FakeMarket(bars, {"require_trend": False, "min_volume_x": 0}, symbols=("AAA", "BBB"))
        trades = backtest.run(m, bars, m.params)
        self.assertGreater(len(trades), 5)
        aaa = [t for t in trades if t["symbol"] == "AAA"]
        bbb = [t for t in trades if t["symbol"] == "BBB"]
        self.assertGreater(sum(t["r"] for t in aaa), 0)
        self.assertLess(sum(t["r"] for t in bbb), 0)

    def test_review_blocks_a_consistent_loser_out_of_sample(self):
        ds = self.days(12)
        trades = []
        for i in range(40):
            sym = "BAD" if i % 3 == 0 else "GOOD"
            r = -1.0 if sym == "BAD" else (1.5 if i % 2 else -0.8)
            trades.append({"symbol": sym, "side": "long", "pnl": r * 100, "r": r, "reason": "x",
                           "exit_time": "2026-11-%02dT15:00:00+00:00" % (1 + i % 28),
                           "features": {"hour": 10 + i % 4, "vol_x": 2.5}})
        m = FakeMarket({}, {"require_trend": False}, symbols=("GOOD", "BAD"))
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "fake")
            for t in trades:
                store.append("trades.jsonl", t)
            bars = {"GOOD": history(ds, trend=0.1)}
            entry = learn.review(m, store, now=dt.datetime(2026, 11, 29, tzinfo=UTC), bars=bars, log=lambda *_: None)
            self.assertTrue(any("block symbol BAD" in a for a in entry["applied"]), entry)
            self.assertIn("BAD", store.read_json("params.json")["params"]["blocked_symbols"])
            self.assertTrue(os.path.exists(store.path("review.md")))

    def test_review_with_few_trades_changes_nothing_from_filters(self):
        m = FakeMarket({}, {})
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "fake")
            e = learn.review(m, store, now=dt.datetime(2026, 11, 29, tzinfo=UTC), bars={}, log=lambda *_: None)
            self.assertEqual(e["applied"], [])


class Misc(unittest.TestCase):
    def test_timemachine_bounds(self):
        bars = history([DAY])
        r = p_target_first(bars, "long", 100, 99, 102, 50, paths=300)
        self.assertAlmostEqual(r["p_target"] + r["p_stop"] + r["p_neither"], 1.0, places=3)
        self.assertIsNone(p_target_first(bars[:5], "long", 100, 99, 102, 50))

    def test_resample(self):
        bars = day_bars(DAY)[:6]
        r = resample(bars, 15)
        self.assertEqual(len(r), 2)
        self.assertEqual(r[0].h, max(b.h for b in bars[:3]))

    def test_market_cost_models(self):
        from markets.india.market import IndiaMarket
        from markets.forex.market import ForexMarket
        from markets.us.market import AlpacaPaper
        im = IndiaMarket(token="")
        f = im.fees("sell", 100, 1000)  # 1 lakh sell
        self.assertGreater(f, 20)
        self.assertLess(f, 60)
        fx = ForexMarket()
        self.assertAlmostEqual(fx.pnl("EURUSD=X", "long", 10000, 1.1, 1.101), 10.0, places=6)
        self.assertAlmostEqual(fx.pnl("USDJPY=X", "long", 10000, 150, 150.1), 1000 / 150.1, places=6)
        self.assertAlmostEqual(fx.spread("EURUSD=X", 1.1), 0.0001)
        with self.assertRaises(ValueError):
            AlpacaPaper("k", "s", base="https://api.alpaca.markets")

    def test_india_session_ist(self):
        from markets.india.market import IndiaMarket
        im = IndiaMarket(token="")
        o, c = im.session(dt.datetime(2026, 11, 30, 5, 0, tzinfo=UTC))
        self.assertEqual(o.astimezone(UTC).time(), dt.time(3, 45))
        self.assertEqual(c.astimezone(UTC).time(), dt.time(10, 0))
        self.assertIsNone(im.session(dt.datetime(2026, 12, 25, 5, 0, tzinfo=UTC)))


class RepoSafety(unittest.TestCase):
    def test_no_credentials_committed(self):
        pat = re.compile(r"eyJ0eXAiOiJKV1Qi[A-Za-z0-9_\-.]{40,}|\b[CPA]K[A-Z0-9]{18,}\b|APCA-API-SECRET-KEY\"?\s*[:=]\s*\"[A-Za-z0-9]{20,}")
        bad = []
        for base, dirs, files in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x not in (".git", "data", "node_modules", "fixtures")]
            for fn in files:
                if fn == "keys.json" and base.endswith("config"):
                    continue  # owner chose to keep keys here; repo must stay private
                if fn.endswith((".py", ".json", ".yml", ".yaml", ".md", ".js", ".html", ".example", ".txt", ".env")):
                    with open(os.path.join(base, fn), errors="ignore") as f:
                        if pat.search(f.read()):
                            bad.append(os.path.join(base, fn))
        self.assertEqual(bad, [])

    def test_no_live_endpoint(self):
        out = subprocess.run(["grep", "-rn", "https://api.alpaca.markets", os.path.join(ROOT, "markets"),
                              os.path.join(ROOT, "core")], capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), "")


class Brain(unittest.TestCase):
    def test_regimes(self):
        from core import brain
        p = merged({})
        t0 = OPEN
        trend = [Bar(t0 + dt.timedelta(minutes=5 * i), 100 + i * .5, 100 + i * .5 + .3, 100 + i * .5 - .1, 100 + i * .5 + .25, 100) for i in range(60)]
        self.assertEqual(brain.symbol_regime(trend, p)[0], "trend")
        chop = [Bar(t0 + dt.timedelta(minutes=5 * i), 100, 100.4, 99.6, 100 + (0.3 if i % 2 else -0.3), 100) for i in range(60)]
        self.assertEqual(brain.symbol_regime(chop, p)[0], "choppy")
        self.assertIsNone(brain.regime_params(p, "choppy"))
        self.assertEqual(brain.regime_params(p, "trend")["target_r"], 3.0)

    def test_decide_never_raises_risk_and_locks_profit(self):
        from core import brain
        p = merged({})
        st = {"day": {"start_equity": 50000, "realized": 0.0}, "week": {"start_equity": 50000, "realized": -5000}}
        d = brain.decide(st, p, "trend", [], 45000, 50000)
        self.assertLessEqual(d["risk_mult"], 1.0)   # behind on the weekly goal: no bigger bets
        self.assertLess(d["risk_mult"], 1.0)        # 10% drawdown cuts risk
        st = {"day": {"start_equity": 50000, "realized": 600.0, "peak_realized": 600.0}, "week": {}}
        self.assertFalse(brain.decide(st, p, "range", [], 50600, 50600, "range")["allow"])  # profit done
        self.assertTrue(brain.decide(st, p, "trend", [], 50600, 50600, "trend")["allow"])   # trend day: keep going
        st = {"day": {"start_equity": 50000, "realized": 200.0, "peak_realized": 800.0}, "week": {}}
        self.assertFalse(brain.decide(st, p, "trend", [], 50200, 50800, "trend")["allow"])  # gave back too much
        st = {"day": {"start_equity": 50000, "realized": 0.0}, "week": {"start_equity": 50000, "realized": 5500}}
        self.assertEqual(brain.decide(st, p, "trend", [], 55500, 55500)["risk_mult"], 0.5)  # goal reached: protect

    def test_min_stop_distance(self):
        p = merged({"require_trend": False, "min_stop_pct": 1.0})
        s = find_signal("AAA", day_bars(DAY)[:7], [], p, OPEN, CLOSE, UTC)
        self.assertGreaterEqual(s["entry"] - s["stop"], s["entry"] * 0.0099)


if __name__ == "__main__":
    unittest.main()


def chain(days, base, trend, last_kw=None):
    """Continuous sessions (each opens at the previous close) drifting by `trend`
    per bar with small wiggles; the last day can use day_bars kwargs instead."""
    import random
    rng = random.Random(7)
    out = []
    for i, d in enumerate(days):
        px = out[-1].c if out else base
        if i == len(days) - 1 and last_kw:
            out += day_bars(d, base=px, seed=i + 3, **last_kw)
            continue
        t0 = dt.datetime.combine(d, dt.time(14, 30), tzinfo=UTC)
        for k in range(78):
            o = px
            c = o + trend + rng.uniform(-0.6, 0.6) * abs(trend or 0.1)
            out.append(Bar(t0 + dt.timedelta(minutes=5 * k), o, max(o, c) + abs(trend) / 2 + 0.05,
                           min(o, c) - abs(trend) / 2 - 0.05, c, 900 if base < 500 else 0))
            px = c
    return out


class SmartAnalysis(unittest.TestCase):
    """Index context + confluence setup (core/analysis.py, setup "smart")."""

    def _market(self, idx_trend):
        from core import analysis  # noqa: F401
        days = [DAY - dt.timedelta(days=k) for k in (6, 5, 2, 1)]
        aaa = chain(days, 100.0, 0.0) + day_bars(DAY, trend=0.12)
        idx = chain(days + [DAY], 1000.0, idx_trend)
        m = FakeMarket({"AAA": aaa, "@IDX": idx}, {"setup": "smart", "require_trend": False, "min_score": 6,
                                                  "allow_short": True}, symbols=("AAA",))
        m.config["context"] = {"indices": {"IDX": "@IDX"}, "default": "IDX"}
        m.fetch_context = lambda now, days=5: {"@IDX": m.bars["@IDX"]}
        return m, aaa, idx

    def test_supertrend_and_index_read(self):
        from core import analysis
        up = chain([DAY - dt.timedelta(days=1), DAY], 100.0, 0.2)
        self.assertEqual(analysis.supertrend(up)[0], 1)
        cut = len(up) - 78
        r = analysis.index_read(up[cut:], up[:cut], UTC, "IDX")
        self.assertEqual(r["bias"], "bullish")
        dn = [Bar(b.t, 200 - b.o, 200 - b.l, 200 - b.h, 200 - b.c, b.v) for b in up]
        self.assertEqual(analysis.index_read(dn[cut:], dn[:cut], UTC, "IDX")["bias"], "bearish")

    def test_smart_trades_with_index_and_skips_against_it(self):
        for trend, want in ((0.4, True), (-0.4, False)):
            m, aaa, idx = self._market(trend)
            with tempfile.TemporaryDirectory() as d:
                store = Store(d, "fake")
                t = OPEN
                while t <= OPEN + dt.timedelta(hours=2):
                    engine.tick(m, store, t, log=lambda *_: None)
                    t += dt.timedelta(minutes=5)
                st = store.read_json("state.json")
                opened = bool(st["positions"]) or bool(store.read_lines("trades.jsonl"))
                self.assertEqual(opened, want, (trend, st.get("plan")))
                plan = st["plan"]
                self.assertEqual(plan["indices"][0]["name"], "IDX")
                self.assertTrue(plan["candidates"])
                if want:
                    pos = list(st["positions"].values()) or store.read_lines("trades.jsonl")
                    self.assertTrue(pos[0]["features"]["setup"].startswith("smart:"))
                    self.assertEqual(pos[0]["features"]["index_bias"], "bullish")

    def test_backtest_uses_context(self):
        m, aaa, idx = self._market(0.4)
        trades = backtest.run(m, {"AAA": aaa, "@IDX": idx}, m.params)
        self.assertTrue(trades)
        self.assertTrue(all(not t["symbol"].startswith("@") for t in trades))
        m2, aaa2, idx2 = self._market(-0.4)
        self.assertEqual([t for t in backtest.run(m2, {"AAA": aaa2, "@IDX": idx2}, m2.params) if t["side"] == "long"], [])


class IndexOptions(unittest.TestCase):
    def _market(self):
        from markets.indexopt.market import IndexOptionsMarket
        m = IndexOptionsMarket(token="")
        m.index_ltp = lambda: {}
        m.option_ltp = lambda pos: None
        m.option_quote = lambda *a, **k: None
        m.params["lab_gate"] = False  # the gate has its own test
        return m

    def test_pricing_and_expiry(self):
        from core import options
        c = options.bs(26000, 26000, 5 / 365, 0.14, "CE")
        p = options.bs(26000, 26000, 5 / 365, 0.14, "PE")
        self.assertTrue(150 < c < 300, c)
        self.assertAlmostEqual(c - p, 26000 * (1 - math.exp(-0.065 * 5 / 365)), delta=1)
        self.assertAlmostEqual(options.implied_vol(c, 26000, 26000, 5 / 365, "CE"), 0.14, places=3)
        self.assertGreater(options.bs(26000, 26000, 1 / 365, 0.14, "CE"), 0)
        tue = dt.date(2026, 12, 1)  # a Tuesday: same-day expiry is skipped
        self.assertEqual(options.expiry_for(tue, {"expiry": "weekly", "weekday": 1}), dt.date(2026, 12, 8))
        self.assertEqual(options.expiry_for(dt.date(2026, 12, 2), {"expiry": "monthly", "weekday": 1}),
                         dt.date(2026, 12, 29))
        self.assertEqual(options.expiry_for(dt.date(2026, 12, 23), {"expiry": "weekly", "weekday": 3},
                                            {"2026-12-24"}), dt.date(2026, 12, 31))

    def _bars(self, trend):
        from markets.india.market import IST
        days = []
        d = dt.date(2026, 11, 30)
        while len(days) < 6:
            if d.weekday() < 5:
                days.append(d)
            d -= dt.timedelta(days=1)
        days = days[::-1]
        import random
        rng = random.Random(3)
        out, px = {}, {"NIFTY": 26000.0, "BANKNIFTY": 60000.0, "SENSEX": 85000.0, "@VIX": 14.0}
        for k in px:
            bl = []
            for i, day in enumerate(days):
                t0 = dt.datetime.combine(day, dt.time(9, 15), tzinfo=IST)
                tr = trend if i == len(days) - 1 else rng.uniform(-0.3, 0.3)
                for j in range(75):
                    o = px[k]
                    c = o if k == "@VIX" else o * (1 + tr / 1000 + rng.uniform(-0.0004, 0.0004))
                    bl.append(Bar(t0 + dt.timedelta(minutes=5 * j), o, max(o, c) * 1.0003, min(o, c) * 0.9997, c, 0))
                    px[k] = c
            out[k] = bl
        for n in ("NIFTY", "BANKNIFTY", "SENSEX"):
            out["@" + n] = out[n]
        return out, days

    def test_backtest_buys_calls_in_uptrend_puts_in_downtrend(self):
        m = self._market()
        for trend, kind in ((0.6, "CE"), (-0.6, "PE")):
            bars, days = self._bars(trend)
            trades = backtest.run(m, bars, m.params, [days[-1]])
            self.assertTrue(trades, trend)
            self.assertTrue(all(t["option"].split(" (")[0].endswith(kind) for t in trades), [t["option"] for t in trades])
            for t in trades:  # 0.5% rule: planned loss per trade within budget
                self.assertLessEqual(t["features"]["risk_mult"], 1.0)
            if trend > 0:
                self.assertGreater(sum(t["pnl"] for t in trades), 0)

    def test_live_tick_opens_option_and_summary(self):
        m = self._market()
        bars, days = self._bars(0.6)
        from markets.india.market import IST
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "indexopt")
            t = dt.datetime.combine(days[-1], dt.time(9, 15), tzinfo=IST)
            end = t + dt.timedelta(hours=6, minutes=20)
            while t <= end:
                engine.tick(m, store, t, log=lambda *_: None, bars=bars)
                t += dt.timedelta(minutes=5)
            trades = store.read_lines("trades.jsonl")
            self.assertTrue(trades)
            st = store.read_json("state.json")
            self.assertEqual(st["positions"], {})  # nothing overnight
            pos_risk = [x for x in trades if x["pnl"] < 0]
            for x in pos_risk:
                self.assertGreater(x["pnl"], -0.5 / 100 * 500000 * 1.6)
            self.assertIn("CE", trades[0]["features"]["option"])
            s = store.read_json("summary.json")
            self.assertEqual(s["stats"]["trades"], len(trades))


class CapitalChange(unittest.TestCase):
    def test_capital_change_is_a_deposit(self):
        m = FakeMarket({}, {})
        st = engine.new_state(m)
        st["capital"], st["balance"], st["peak_equity"] = 50000, 51000, 52000
        st["day"] = {"start_equity": 50500}
        engine.apply_capital_change(st, m, log=lambda *_: None)
        self.assertEqual(st["capital"], 100000)
        self.assertEqual(st["balance"], 101000)
        self.assertEqual(st["peak_equity"], 102000)
        self.assertEqual(st["day"]["start_equity"], 100500)
        engine.apply_capital_change(st, m, log=lambda *_: None)
        self.assertEqual(st["balance"], 101000)


class HedgeAndSweep(unittest.TestCase):
    def setUp(self):
        self.c = IndexOptions()
        self.m = self.c._market()

    def test_auto_hedge_when_iv_high_and_risk_capped(self):
        from core import options
        from markets.india.market import IST
        p = merged(dict(self.m.params, hedge_mode="auto", hedge_iv=0.17, deploy_pct=80))
        now = dt.datetime(2026, 11, 25, 11, 0, tzinfo=IST)  # Wednesday: next NIFTY expiry 6 days away
        sig = {"side": "long", "entry": 26000.0, "stop": 25950.0, "target": 26100.0}
        o, why = options.plan_trade(self.m, "NIFTY", sig, now, 0.20, 200000, 200000, p, 1.0)
        self.assertIsNotNone(o, why)
        self.assertGreater(o["hedge_strike"], 26100)
        self.assertLess(o["premium"], o["long_premium"])  # net debit cheaper than the naked call
        self.assertLessEqual(o["est_loss"], 200000 * 0.02 + 1)
        self.assertGreater(o["capital_pct"], 40)  # deploy mode puts most of the capital to work
        o2, _ = options.plan_trade(self.m, "NIFTY", sig, now, 0.12, 200000, 200000, p, 1.0)
        self.assertIsNone(o2["hedge_strike"])  # cheap options: no hedge

    def test_sweep_and_reclaim_adds_within_cap(self):
        from core import options
        from markets.india.market import IST
        p = merged(dict(self.m.params, sweep_add=True, max_trade_risk_pct=3.0, deploy_pct=0))
        t0 = dt.datetime(2026, 11, 30, 10, 0, tzinfo=IST)
        bars = [Bar(t0 + dt.timedelta(minutes=5 * i), 26000, 26010, 25990, 26000, 0) for i in range(14)]
        # sweep: dips to 25975 (below the 25990 lows) and closes back up at 26002 with a long wick
        bars.append(Bar(t0 + dt.timedelta(minutes=70), 25992, 26003, 25975, 26002, 0))
        sig = {"side": "long", "entry": 26005.0, "stop": 25940.0, "target": 26135.0,
               "bar_time": t0.isoformat(), "features": {}}
        t0 = t0.replace(day=25)
        bars = [Bar(b.t.replace(day=25), b.o, b.h, b.l, b.c, 0) for b in bars]
        o, _ = options.plan_trade(self.m, "NIFTY", sig, t0, 0.13, 200000, 200000, p, 1.0)
        pos = options._new_position(self.m, "NIFTY", sig, o, "range", "range",
                                     {"risk_mult": 1.0, "notes": []}, p, t0.isoformat(), {})
        before = pos["qty"]
        note = options.sweep_add(self.m, pos, bars, p, 12.0, bars[-1].t + dt.timedelta(minutes=5), 200000)
        self.assertIsNotNone(note)
        self.assertGreater(pos["qty"], before)
        self.assertLess(pos["spot"]["stop"], 25975)
        hold = bars[-1].t + dt.timedelta(minutes=60)
        x, _ = options.exit_cost(self.m, pos, 1, options.prem_now(pos, pos["spot"]["stop"], hold, IST), pos["spot"]["stop"], hold)
        self.assertLessEqual((pos["entry"] - x) * pos["qty"], 200000 * 0.03 + 50)
        # only once per trade
        self.assertIsNone(options.sweep_add(self.m, pos, bars, p, 12.0, bars[-1].t + dt.timedelta(minutes=5), 200000))


class USOptionsAndManage(unittest.TestCase):
    def test_daily_expiry_and_us_close(self):
        from core import options
        from markets.us.market import NY
        self.assertEqual(options.expiry_for(dt.date(2026, 12, 4), {"expiry": "daily"}), dt.date(2026, 12, 7))  # Fri -> Mon
        self.assertEqual(options.expiry_for(dt.date(2026, 12, 24), {"expiry": "daily"}, {"2026-12-25"}),
                         dt.date(2026, 12, 28))
        self.assertEqual(options.close_time(NY), dt.time(16, 0))
        t = options.years_left(dt.datetime(2026, 12, 7, 15, 0, tzinfo=NY), dt.date(2026, 12, 7), NY)
        self.assertAlmostEqual(t * 365 * 24, 1.0, delta=0.05)

    def test_usopt_backtest_buys_calls_in_uptrend(self):
        from markets.usopt.market import USOptionsMarket
        from markets.us.market import NY
        import random
        m = USOptionsMarket()
        self.assertEqual(m.capital, 50000)  # shared US pool
        self.assertEqual(m.pool["markets"], ["us", "usopt"])
        days, d = [], dt.date(2026, 11, 27)
        while len(days) < 6:
            if d.weekday() < 5:
                days.append(d)
            d -= dt.timedelta(days=1)
        days = days[::-1]
        rng = random.Random(5)
        bars, px = {}, {"SPY": 680.0, "QQQ": 610.0, "@VIX": 15.0}
        for k in px:
            bl = []
            for i, day in enumerate(days):
                t0 = dt.datetime.combine(day, dt.time(9, 30), tzinfo=NY)
                tr = 0.6 if i == len(days) - 1 else rng.uniform(-0.3, 0.3)
                for j in range(78):
                    o = px[k]
                    c = o if k == "@VIX" else o * (1 + tr / 1000 + rng.uniform(-0.0004, 0.0004))
                    bl.append(Bar(t0 + dt.timedelta(minutes=5 * j), o, max(o, c) * 1.0003, min(o, c) * 0.9997, c, 0))
                    px[k] = c
            bars[k] = bl
        bars["@SPY"], bars["@QQQ"] = bars["SPY"], bars["QQQ"]
        trades = backtest.run(m, bars, m.params, [days[-1]])
        self.assertTrue(trades)
        self.assertTrue(all(" CE" in t["option"] or t["option"].split(" (")[0].endswith("CE") for t in trades),
                        [t["option"] for t in trades])
        for t in trades:
            self.assertGreater(t["pnl"], -50000 * 0.025)

    def test_stock_partial_and_sweep_add(self):
        from core import manage
        m = FakeMarket({}, {})
        pos = {"symbol": "X", "side": "long", "qty": 100, "entry": 100.0, "stop": 99.0, "initial_stop": 99.0,
               "entry_fees": 1.0}
        b = Bar(OPEN, 100.5, 101.2, 100.4, 101.0, 0)
        lvl = manage.partial_check(pos, b, {"partial_r": 1.0})
        self.assertEqual(lvl, 101.0)
        self.assertEqual(manage.apply_partial(pos), 50)
        self.assertEqual(pos["stop"], 100.0)
        self.assertIsNone(manage.partial_check(pos, b, {"partial_r": 1.0}))
        # sweep add on an under-water long
        pos = {"symbol": "X", "side": "long", "qty": 100, "entry": 100.0, "stop": 98.0, "initial_stop": 98.0,
               "entry_fees": 0.0}
        bars = [Bar(OPEN + dt.timedelta(minutes=5 * i), 99.6, 99.8, 99.4, 99.6, 0) for i in range(14)]
        bars.append(Bar(OPEN + dt.timedelta(minutes=70), 99.45, 99.7, 99.0, 99.65, 0))
        p = {"sweep_add": True, "max_trade_risk_pct": 1.0, "leverage": 4}
        add = manage.sweep_add(m, pos, bars, 0.4, p, 100000, 100000)
        self.assertIsNotNone(add)
        self.assertEqual(pos["qty"], 100 + add[0])
        self.assertLess(pos["stop"], 99.0)
        self.assertLessEqual((pos["entry"] - pos["stop"]) * pos["qty"], 1000 + 5)
        self.assertIsNone(manage.sweep_add(m, pos, bars, 0.4, p, 100000, 100000))

    def test_backtest_books_partial_and_keeps_rest(self):
        ds = BacktestAndLearn().days(10)
        bars = {"AAA": history(ds, trend=0.1, breakout_at=6)}
        m = FakeMarket(bars, {"require_trend": False, "min_volume_x": 0}, symbols=("AAA",))
        base = backtest.run(m, bars, m.params)
        tr = backtest.run(m, bars, dict(merged(m.params), partial_r=1.0))
        reasons = [t["reason"] for t in tr]
        self.assertIn("partial", reasons)
        self.assertEqual(len([r for r in reasons if r != "partial"]), len(base))  # the rest still closes once


class ProfitLock(unittest.TestCase):
    def test_stop_moves_to_entry_after_be_r(self):
        p = merged({"be_r": 0.6})
        pos = {"side": "long", "entry": 100.0, "stop": 99.0, "initial_stop": 99.0, "target": 102.0,
               "opened_at": OPEN.isoformat()}
        step_exit(pos, Bar(OPEN, 100.0, 100.5, 99.9, 100.4, 0), p, 0.5, CLOSE)
        self.assertEqual(pos["stop"], 99.0)
        step_exit(pos, Bar(OPEN + dt.timedelta(minutes=5), 100.4, 100.7, 100.3, 100.5, 0), p, 0.5, CLOSE)
        self.assertAlmostEqual(pos["stop"], 100.1)
        hit = step_exit(pos, Bar(OPEN + dt.timedelta(minutes=10), 100.5, 100.5, 99.5, 99.6, 0), p, 0.5, CLOSE)
        self.assertEqual(hit, (100.1, "stop"))


class FocusMode(unittest.TestCase):
    def test_paused_market_takes_no_new_entries(self):
        st = {"day": {}, "positions": {}}
        ok, why = allow_entry(st, "X", merged({"entries_paused": True}))
        self.assertFalse(ok)
        self.assertIn("paused", why)


class StrategyLab(unittest.TestCase):
    def _setup(self):
        ds = BacktestAndLearn().days(30)
        bars = {"AAA": history(ds, trend=0.1, breakout_at=6), "BBB": history(ds, trend=-0.1, base=50, breakout_at=6)}
        m = FakeMarket(bars, {"require_trend": False, "min_volume_x": 0}, symbols=("AAA", "BBB"))
        return m, bars, ds

    def test_walk_forward_report_and_gate(self):
        from core import lab
        m, bars, ds = self._setup()
        rep = lab.walk_forward(m, bars, merged(m.params), ds, backtest.run, log=lambda *_: None)
        self.assertEqual(rep["candidates"], len(lab.candidates({})))
        self.assertTrue(rep["folds"])
        for f in rep["folds"]:  # test windows never overlap the training window
            self.assertGreaterEqual(dt.date.fromisoformat(f["from"]), ds[rep["train"]])
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "fake")
            st = engine.new_state(m)
            p = lab.gate(m, store, st, dict(merged(m.params), lab_gate=True), log=lambda *_: None)
            self.assertTrue(p["entries_paused"])  # no lab yet -> watch only
            rep["passed"], rep["pick"], rep["pick_label"] = True, {"setup": "orb", "stop_atr": 1.0}, "orb"
            store.write_json("lab.json", rep)
            p = lab.gate(m, store, st, dict(merged(m.params), lab_gate=True), log=lambda *_: None)
            self.assertFalse(p["entries_paused"])
            self.assertEqual(p["setup"], "orb")
            st["equity"] = m.capital * 0.93  # 7% drawdown -> breaker
            st["pool_peak"] = m.capital
            p = lab.gate(m, store, st, dict(merged(m.params), lab_gate=True), log=lambda *_: None)
            self.assertTrue(p["entries_paused"])
            self.assertIn("circuit breaker", p["pause_why"])

    def test_candle_patterns(self):
        from core import candles
        prev = Bar(OPEN, 101, 101.2, 99.8, 100, 0)
        b = Bar(OPEN, 99.9, 101.6, 99.8, 101.5, 0)
        self.assertTrue(candles.bullish_engulfing(prev, b))
        self.assertTrue(candles.hammer(Bar(OPEN, 100, 100.2, 98.5, 100.15, 0)))
        self.assertEqual(candles.confirms([prev, b], "long"), "bullish engulfing")
        self.assertIsNone(candles.confirms([prev, b], "short"))

    def test_option_risk_guard(self):
        from core import options
        st = {"positions": {"NIFTY": {"spot": {"side": "short"}, "features": {"risk_pct": 1.0}}},
              "day": {"start_equity": 100000, "realized": -1500}}
        self.assertIn("same direction", options.risk_guard(st, {"side": "short"}, None, {"max_same_side": 1}))
        self.assertIsNone(options.risk_guard(st, {"side": "long"}, None, {"max_same_side": 1}))
        self.assertIn("daily loss", options.risk_guard(st, {"side": "long"}, {"risk_pct": 1.0},
                                                        {"max_same_side": 1, "daily_loss_limit_pct": 2.0}))


class PriceActionNewsShadow(unittest.TestCase):
    def test_structure_fake_sweep(self):
        from core import pa
        up, px = [], 100.0
        for i in range(40):  # zig-zag up: higher highs and higher lows
            px += 0.5 if (i // 3) % 2 == 0 else -0.25
            up.append(Bar(OPEN + dt.timedelta(minutes=5 * i), px, px + 0.1, px - 0.1, px, 0))
        self.assertEqual(pa.structure(up), "up")
        self.assertTrue(pa.fake_breakout(Bar(OPEN, 100, 102, 99.9, 100.4, 0), "long"))
        self.assertFalse(pa.fake_breakout(Bar(OPEN, 100, 101, 99.9, 100.95, 0), "long"))
        bars = [Bar(OPEN + dt.timedelta(minutes=5 * i), 100, 100.3, 99.8, 100, 0) for i in range(14)]
        bars.append(Bar(OPEN + dt.timedelta(minutes=70), 100.0, 100.2, 99.0, 100.1, 0))
        r = pa.sweep_reversal(bars, bars, 0.5)
        self.assertEqual(r[0], "long")

    def test_news_tagging_and_shock(self):
        from core import news
        it = news.tag({"title": "RBI holds repo rate, Sensex jumps", "t": OPEN.isoformat()})
        self.assertTrue(it["high"])
        self.assertEqual(it["tone"], "bullish")
        st = {"news": {"items": [it]}}
        self.assertIsNotNone(news.shock(st, OPEN + dt.timedelta(minutes=5), {}))
        self.assertIsNone(news.shock(st, OPEN + dt.timedelta(minutes=60), {}))

    def test_shadow_records_virtual_trades(self):
        from core import shadow
        ds = BacktestAndLearn().days(6)
        bars = {"AAA": history(ds, trend=0.1, breakout_at=6)}
        m = FakeMarket(bars, {"require_trend": False, "min_volume_x": 0}, symbols=("AAA",))
        p = merged(m.params)
        day = ds[-1]
        open_dt = dt.datetime.combine(day, dt.time(14, 30), tzinfo=UTC)
        close_dt = open_dt + dt.timedelta(hours=6, minutes=30)
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "fake")
            st = engine.new_state(m)
            bl = bars["AAA"]
            for k in range(5, 78):
                now = open_dt + dt.timedelta(minutes=5 * k)
                done = [b for b in bl if b.t + dt.timedelta(minutes=5) <= now]
                split = {"AAA": ([b for b in done if b.t >= open_dt], [b for b in done if b.t < open_dt])}
                shadow.update(m, store, st, split, p, None, {}, open_dt, close_dt, now, log=lambda *_: None)
            rows = store.read_lines("shadow.jsonl")
            self.assertTrue(rows)
            self.assertTrue(shadow.stats(store))


class HealthAndTelegram(unittest.TestCase):
    def test_classify_and_evaluate(self):
        from core import health, http
        self.assertEqual(health.classify(http.HTTPError(401, "Invalid token", "https://x/y")), "token")
        self.assertEqual(health.classify(http.HTTPError(429, "slow down", "https://x/y")), "limit")
        import urllib.error
        self.assertEqual(health.classify(urllib.error.URLError("timed out")), "network")
        m = FakeMarket({}, {})
        st = engine.new_state(m)
        health.note("upstox", http.HTTPError(401, "Invalid token", "https://x/y"))
        issues, resolved = health.evaluate(m, st, OPEN + dt.timedelta(hours=1), {"AAA": ([], [])}, (OPEN, CLOSE), {})
        codes = {i["code"] for i in issues}
        self.assertIn("token", codes)
        self.assertIn("data", codes)  # open for an hour, no candle
        self.assertEqual(st["health"]["status"], "error")
        # token error stays 10 min (no flapping), then resolves
        issues, _ = health.evaluate(m, st, OPEN + dt.timedelta(hours=1, minutes=5), None, None, {})
        self.assertIn("token", {i["code"] for i in issues})
        issues, resolved = health.evaluate(m, st, OPEN + dt.timedelta(hours=1, minutes=20), None, None, {})
        self.assertNotIn("token", {i["code"] for i in issues})
        self.assertIn("token", {i["code"] for i in resolved})

    def test_notifier_without_token_is_silent_and_dedupes(self):
        from core import notify
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        m = FakeMarket({}, {})
        st = {}
        n = notify.Notifier(m, st)
        n.add("hello", key="k1")
        n.add("hello again", key="k1")
        self.assertEqual(len(n.msgs), 1)
        n.flush()
        self.assertIn("not set up", st["_telegram"])
        self.assertFalse(notify.send_simple("x"))

    def test_pmap_keeps_order_and_errors(self):
        from core import http
        res = http.pmap(lambda x: 10 // x, [1, 0, 2])
        self.assertEqual(res[0], (1, 10))
        self.assertIsInstance(res[1][1], ZeroDivisionError)
        self.assertEqual(res[2], (2, 5))
