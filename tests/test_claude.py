import datetime as dt
import json
import os
import re
import tempfile
import types
import unittest
from unittest import mock

from helpers import UTC
from core import claude_api, claude_brain, lab, nightly, options, traffic
from core.bars import Bar
from core.store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = dt.datetime(2026, 11, 24, 6, 0, tzinfo=UTC)  # 11:30 IST, a Tuesday
KEY = {"ANTHROPIC_API_KEY": "test"}
TAKE = {"action": "take", "confidence": 80, "stop": 0, "target": 0, "reason": "trend saaf", "main_risk": "VIX"}


class FakeClient:
    def __init__(self, answer=None, stop="end_turn", exc=None, tokens=(2000, 500)):
        self.answer, self.stop, self.exc, self.tokens, self.calls = answer, stop, exc, tokens, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        u = types.SimpleNamespace(input_tokens=self.tokens[0], output_tokens=self.tokens[1],
                                  cache_read_input_tokens=0, cache_creation_input_tokens=0)
        a = self.answer(kw) if callable(self.answer) else self.answer
        return types.SimpleNamespace(stop_reason=self.stop, usage=u,
                                     content=[types.SimpleNamespace(type="text", text=json.dumps(a))])


def ask(d, c, kind="event", now=NOW, writer="live", cfg=None):
    return claude_api.ask(d, kind, "sys", {"a": 1}, {"type": "object"}, now, writer, cfg, c, lambda *_: None)


class Api(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cfg = claude_api.config()

    def test_no_key_means_no_call(self):
        c = FakeClient({})
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertEqual(ask(self.d, c), (None, "no API key yet"))
            self.assertEqual(claude_api.meter(self.d, NOW)["status"], "no_key")
        self.assertEqual(c.calls, [])

    def test_daily_caps_hold_and_total_is_25(self):
        c = FakeClient({"x": 1})
        with mock.patch.dict(os.environ, KEY):
            for kind in ("plan", "event", "check") * 20:
                ask(self.d, c, kind)
            self.assertEqual(len(c.calls), 22)
            for _ in range(10):
                ask(self.d, c, "review", writer="nightly")
            self.assertEqual(len(c.calls), 25)
            self.assertEqual(claude_api.meter(self.d, NOW)["calls_today"], 25)
            ask(self.d, c, now=NOW + dt.timedelta(days=1))
            self.assertEqual(len(c.calls), 26)

    def test_monthly_budget_counts_the_next_call_first(self):
        c = FakeClient({"x": 1}, tokens=(0, 1_000_000))  # Rs 930 per big call
        with mock.patch.dict(os.environ, KEY):
            for i in range(5):
                ask(self.d, c, "check", now=NOW - dt.timedelta(days=i))
            self.assertEqual(len(c.calls), 2)
            self.assertIn("budget", ask(self.d, c, "check")[1])
            self.assertIsNone(ask(self.d, c, "check", now=NOW + dt.timedelta(days=30))[1])

    def test_failures_return_none_and_are_logged(self):
        import importlib.util
        with mock.patch.dict(os.environ, KEY):
            self.assertIsNone(ask(self.d, FakeClient({}, stop="refusal"))[0])
            self.assertIsNone(ask(self.d, FakeClient({}, stop="max_tokens"))[0])
            if importlib.util.find_spec("anthropic"):
                import anthropic
                import httpx2 as httpx
                rq = httpx.Request("POST", "https://x")
                mk = lambda cls, code, msg: cls(msg, response=httpx.Response(code, request=rq), body=None)
                e = FakeClient(exc=mk(anthropic.BadRequestError, 400, "Your credit balance is too low"))
                self.assertEqual(ask(self.d, e)[1], "no credit")
                c = FakeClient({"x": 1})
                self.assertIn("within the hour", ask(self.d, c)[1])
                self.assertIsNone(ask(self.d, c, now=NOW + dt.timedelta(minutes=61))[1])
                t = FakeClient(exc=anthropic.APITimeoutError(request=rq))
                self.assertEqual(ask(self.d, t, now=NOW + dt.timedelta(minutes=62))[1], "timeout")
                self.assertGreater(claude_api.usage_rows(self.d)[-1]["usd"], 0)

    def _gemini(self, replies, env, kind="check", now=NOW):
        """Runs ask() against a fake Gemini server; replies = [(status, body)]."""
        import io
        import urllib.error
        seen = []

        def urlopen(req, timeout):
            seen.append(req)
            code, body = replies[min(len(seen), len(replies)) - 1]
            raw = json.dumps(body).encode()
            if code != 200:
                raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(raw))
            return io.BytesIO(raw)
        with mock.patch.dict(os.environ, dict({"ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": ""}, **env)), \
                mock.patch.object(claude_api.urllib.request, "urlopen", urlopen):
            ans = claude_api.ask(self.d, kind, "sys", {"a": 1}, claude_brain.CHECK_SCHEMA, now, cfg=self.cfg, log=lambda *_: None)
            return ans, seen, claude_api.meter(self.d, now)

    @staticmethod
    def reply(ans, reason="STOP"):
        return 200, {"candidates": [{"finishReason": reason, "content": {"parts": [{"text": json.dumps(ans)}]}}],
                     "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3}}

    def test_gemini_is_used_when_only_its_key_is_set(self):
        (ans, err), seen, m = self._gemini([self.reply(TAKE)], {"GEMINI_API_KEY": "g"})
        self.assertEqual((ans, err), (TAKE, None))
        self.assertNotIn("=g", seen[0].full_url)  # the key travels in a header, not in the address
        self.assertEqual((m["provider"], m["status"], m["inr_month"], m["calls_today"]), ("Gemini", "on", 0, 1))

    def test_gemini_failures_never_reach_the_trade(self):
        g = {"GEMINI_API_KEY": "g"}
        self.assertEqual(self._gemini([(404, {}), self.reply(TAKE)], g)[0], (TAKE, None))  # model retired: next one
        self.assertEqual(self._gemini([(429, {})], g)[0], (None, "rate limited"))
        self.assertIn("form", self._gemini([self.reply(dict(TAKE, action="double"))], g)[0][1])
        self.assertIn("stopped", self._gemini([self.reply(TAKE, "SAFETY")], g)[0][1])
        self.assertEqual(self._gemini([(400, {"reason": "API_KEY_INVALID"})], g)[0], (None, "key rejected"))
        self.assertIn("within the hour", self._gemini([self.reply(TAKE)], g)[0][1])

    def test_claude_first_and_gemini_when_claude_has_no_credit(self):
        both, rows = {"ANTHROPIC_API_KEY": "a", "GEMINI_API_KEY": "g"}, []
        with mock.patch.dict(os.environ, both):
            self.assertEqual(claude_api.provider(rows, NOW), "claude")
            rows = [{"t": NOW.isoformat(), "kind": "check", "model": "claude-sonnet-5-6", "ok": False, "err": "no credit"}]
            self.assertEqual(claude_api.provider(rows, NOW), "gemini")
            self.assertEqual(claude_api.provider(rows, NOW + dt.timedelta(hours=2)), "claude")
            rows[0].update(err=None, usd=1000)
            self.assertEqual(claude_api.provider(rows, NOW), "gemini")

    def test_key_only_from_environment(self):
        with open(os.path.join(ROOT, "config", "keys.json")) as f:
            self.assertNotIn("ANTHROPIC_API_KEY", json.load(f))
        out = os.popen("git -C '%s' grep -lE 'sk-ant-[A-Za-z0-9]'" % ROOT).read()
        self.assertEqual(out.replace("tests/test_claude.py", "").strip(), "")


def opt_market(up=True, now=NOW):
    """Index options market on made-up candles: 3 earlier days, then a clean trend today."""
    from markets.indexopt.market import IndexOptionsMarket
    m = IndexOptionsMarket(token="")
    m.capital = 200000
    bars = {}
    for sym, px in (("NIFTY", 25000.0), ("BANKNIFTY", 57000.0), ("SENSEX", 82000.0)):
        out, p = [], px
        for back in (6, 5, 4, 1, 0):
            o, _ = m.session(now - dt.timedelta(days=back)) or (None, None)
            if not o:
                continue
            for i in range(75):
                drift = (0.00035 if up else -0.00035) if back == 0 else 0.00002
                q = p * (1 + drift + (0.0002 if i % 4 else -0.0005))
                out.append(Bar(o + dt.timedelta(minutes=5 * i), p, max(p, q) * 1.0002, min(p, q) * 0.9998, q, 0))
                p = q
        bars[sym] = bars["@" + sym] = out
    m.option_quote = lambda *a: None
    m.option_ltp = lambda pos: None
    m._get = lambda path: None
    m.index_ltp = lambda: {}
    return m, bars


class BrainRules(unittest.TestCase):
    def setUp(self):
        fake = types.SimpleNamespace(flows=lambda: None, heavyweights=lambda n: None, chain=lambda i, now: None)
        p = mock.patch.object(claude_brain, "intel", lambda m, s: fake)
        p.start()
        self.addCleanup(p.stop)

    SIG = {"symbol": "NIFTY", "side": "long", "entry": 25000.0, "stop": 24950.0, "target": 25100.0, "atr": 20.0,
           "features": {}}

    def test_levels_are_clamped(self):
        s, t = claude_brain.clamp_levels(self.SIG, 24997, 26000)  # "2-3 point" stop, dream target
        self.assertEqual((s, t), (24960.0, 25120.0))
        s, t = claude_brain.clamp_levels(self.SIG, 24000, 25010)
        self.assertEqual((s, t), (24920.0, 25096.0))
        s, t = claude_brain.clamp_levels(self.SIG, 25050, 24900)  # wrong side: the rule's own levels
        self.assertEqual((s, t), (24950.0, 25100.0))
        sh = dict(self.SIG, side="short", stop=25050.0, target=24900.0)
        self.assertEqual(claude_brain.clamp_levels(sh, 25060, 24880), (25060.0, 24880.0))

    def test_rebase_needs_a_close_price(self):
        self.assertTrue(claude_brain.rebase(dict(self.SIG), 25010.0))
        for px in (25030.0, 24940.0, 25200.0, None):
            self.assertFalse(claude_brain.rebase(dict(self.SIG), px))

    def run_day(self, answer, key="test", **brain_state):
        d = tempfile.mkdtemp()
        m, bars = opt_market()
        store = Store(d, "indexopt")
        store.write_json("lab.json", {"ran_at": dt.datetime.now(UTC).isoformat(), "passed": True, "pick_label": "x",
                                      "pick": {"setup": "smart", "news_monitor": False}})
        if brain_state:
            Store(d, "claude").write_json("live.json", brain_state)
        c = FakeClient(answer)
        o, _ = m.session(NOW)
        # the environment has no network: the tick's news refresh is stubbed
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": key}), mock.patch.object(claude_api, "_client", lambda cfg, kind=None: c), \
                mock.patch("core.news.refresh", lambda *a, **k: {}):
            for i in range(-2, 72):
                st = options.tick(m, store, o + dt.timedelta(minutes=5 * i, seconds=20), lambda *_: None, bars)
        rows = store.read_lines("trades.jsonl")
        return d, c, st, rows

    @staticmethod
    def answer(action="take", conf=80):
        def f(kw):
            pay = json.loads(kw["messages"][0]["content"])
            if "trade" in pay:
                t = pay["trade"]
                return dict(TAKE, action=action, confidence=conf, stop=t["rule_stop"], target=t["rule_target"])
            if "event" in pay:
                return {"impact": "low", "direction": "unclear", "pause_min": 0, "summary": "ok"}
            return {"mood": "bullish", "risk_mode": "normal", "summary": "plan", "watch": [], "risks": []}
        return f

    def test_no_key_trades_on_the_rules_alone(self):
        _, c, _, rows = self.run_day(self.answer(), key="")
        self.assertEqual(c.calls, [])
        self.assertTrue(rows)

    def test_take_skip_and_low_confidence(self):
        d, c, st, rows = self.run_day(self.answer())
        self.assertTrue(rows)
        self.assertEqual(rows[0]["features"]["claude"]["confidence"], 80)
        live = Store(d, "claude").read_json("live.json")
        self.assertEqual(live["plan"]["mood"], "bullish")
        self.assertTrue(live["since"])
        kinds = [r["kind"] for r in claude_api.usage_rows(d)]
        self.assertEqual(kinds.count("plan"), 1)
        for a in (self.answer("skip"), self.answer(conf=55)):
            d, c, st, rows = self.run_day(a)
            self.assertEqual(rows, [])
            self.assertTrue(any("AI" in x["why"] for x in st["day"]["decisions"]))
            self.assertFalse(Store(d, "claude").read_json("live.json")["checks"][0]["take"])

    def test_plan_can_stop_the_day_but_never_raises_risk(self):
        plan = {"date": "2026-11-24", "risk_mode": "no_trade", "mood": "unclear", "summary": "budget day"}
        _, c, st, rows = self.run_day(self.answer(), plan=plan)
        self.assertEqual(rows, [])
        self.assertEqual(c.calls, [])
        full = self.run_day(self.answer(), key="")[3]
        low = self.run_day(self.answer(conf=62))[3]
        self.assertTrue(all(b["qty"] <= full[0]["qty"] for b in low))

    def test_breaker_cannot_be_overridden(self):
        m, bars = opt_market()
        d = tempfile.mkdtemp()
        store = Store(d, "indexopt")
        from core.engine import new_state
        st = dict(new_state(m), breaker={"at": "2099-01-01T00:00:00+00:00", "why": "pool down"})
        store.write_json("state.json", st)
        store.write_json("lab.json", {"ran_at": dt.datetime.now(UTC).isoformat(), "passed": True, "pick_label": "x",
                                      "pick": {"setup": "smart", "news_monitor": False}})
        c = FakeClient(self.answer())
        o, _ = m.session(NOW)
        with mock.patch.dict(os.environ, KEY), mock.patch.object(claude_api, "_client", lambda cfg, kind=None: c), \
                mock.patch("core.news.refresh", lambda *a, **k: {}):
            for i in range(12, 40):
                st = options.tick(m, store, o + dt.timedelta(minutes=5 * i, seconds=20), lambda *_: None, bars)
        self.assertEqual((st["positions"], st["day"]["trades"]), ({}, 0))


class Intel(unittest.TestCase):
    def test_chain_and_flows(self):
        from markets.india.intel import summarize_chain, summarize_flows
        row = lambda k, c, p: {"strike_price": k, "underlying_spot_price": 25010, "call_options": {"market_data": {"oi": c, "prev_oi": c / 2}},
                               "put_options": {"market_data": {"oi": p, "prev_oi": p}}}
        s = summarize_chain([row(24900, 10, 300), row(25000, 100, 200), row(25100, 400, 10)])
        self.assertEqual((s["pcr"], s["max_pain"], s["call_oi_walls"][0], s["put_oi_walls"][0]), (1.0, 25000, 25100, 24900))
        self.assertEqual(s["put_writing_today"], [])
        self.assertIsNone(summarize_chain([]))
        self.assertEqual(summarize_flows([{"buy_amount": 12000.5, "sell_amount": 14001.0}], None, None),
                         {"fii_cash_net_cr_newest_first": [-2000]})
        f = summarize_flows([{"buy_amount": 3e7, "sell_amount": 5e7}], None, [{"total_long_contracts": 1, "total_short_contracts": 3}])
        self.assertEqual(f, {"fii_cash_net_cr_newest_first": [-2], "fii_index_futures_long_pct": 25.0})


class Traffic(unittest.TestCase):
    def rows(self, n, win=1500, loss=-1000, every=2, start=0):
        t0 = dt.datetime(2027, 1, 1, tzinfo=UTC)
        return [{"id": str(start + i), "pnl": win if i % every else loss, "entry_time": (t0 + dt.timedelta(hours=start + i)).isoformat(),
                 "exit_time": (t0 + dt.timedelta(hours=start + i, minutes=30)).isoformat()} for i in range(n)]

    def sig(self, rows, ok=True, since="2026-12-24T00:00:00+00:00"):
        return traffic.signal({"indexopt": rows, "india": []}, 200000, {"indexopt": ok}, since)

    def test_colours(self):
        self.assertEqual(self.sig([])["color"], "red")
        good = self.rows(100, win=1700)
        s = self.sig(good)
        self.assertEqual((s["color"], s["start_inr"]), ("green", 10000))
        self.assertEqual(self.sig(self.rows(200, win=2100))["start_inr"], 30000)
        self.assertEqual(self.sig(good, ok=False)["color"], "yellow")
        self.assertEqual(self.sig(good[:40])["color"], "yellow")
        self.assertEqual(self.sig(good, since=None)["trades"], 0)
        worse = self.sig(good + self.rows(30, win=1050, loss=-1100, start=100))
        self.assertEqual(worse["color"], "yellow")
        self.assertIsNone(worse["start_inr"])
        self.assertEqual(self.sig(good + self.rows(30, win=100, start=100))["color"], "red")

    def test_half_booked_trade_counts_once(self):
        a = self.rows(1)[0]
        s = self.sig([dict(a, pnl=500), dict(a, pnl=-200)])
        self.assertEqual((s["trades"], s["pnl"]), (1, 300))
        self.assertEqual(traffic.signal({"x": [a]}, 1e5, {}, "2026", {a["id"]})["trades"], 0)


class Nightly(unittest.TestCase):
    def test_only_listed_experiments(self):
        p = {"no_entries_first_min": 45, "structure_stop": True}
        self.assertEqual(nightly.valid("india", "no_entries_first_min", "30", p), ("no_entries_first_min", 30))
        self.assertEqual(nightly.valid("india", "structure_stop", "false", p), ("structure_stop", False))
        for k, v in (("risk_per_trade_pct", "5"), ("max_drawdown_pct", "50"), ("no_entries_first_min", "0"),
                     ("no_entries_first_min", "45"), ("lab_gate", "false")):
            self.assertIsNone(nightly.valid("india", k, v, p))
        risky = re.compile("risk|leverage|position|loss|drawdown|gate|probation|lots|breaker|claude")
        self.assertFalse([k for m in ("india", "indexopt") for k in nightly.space(m) if risky.search(k)])

    def test_adoption_rule(self):
        b = {"n": 100, "avg_r": 0.0, "blocks": [0, 0, 0, 0]}
        self.assertTrue(nightly.better(b, {"n": 100, "avg_r": 0.1, "blocks": [0.1, 0.1, -0.1, 0.2]}))
        self.assertFalse(nightly.better(b, {"n": 100, "avg_r": 0.1, "blocks": [0.3, 0.2, 0.1, -0.1]}))  # newest got worse
        self.assertFalse(nightly.better(b, {"n": 100, "avg_r": 0.02, "blocks": [0.1, 0.1, 0.1, 0.1]}))
        self.assertFalse(nightly.better(b, {"n": 20, "avg_r": 0.5, "blocks": [1, 1, 1, 1]}))

    def test_job_scores_skips_and_runs_once_a_day(self):
        m, bars = opt_market()
        m.fetch_all = lambda *a, **k: bars
        d = tempfile.mkdtemp()
        stores = {"indexopt": Store(d, "indexopt")}
        px = [b for b in bars["NIFTY"] if b.t >= NOW][0].o
        Store(d, "claude").write_json("live.json", {"checks": [{
            "t": NOW.isoformat(), "market": "indexopt", "symbol": "NIFTY", "side": "long", "take": False, "confidence": 40,
            "entry": px, "rule_stop": px - 60, "rule_target": px + 60}]})
        c = FakeClient({"summary": "s", "mistakes": [], "lessons": ["l1"], "experiments": [
            {"market": "indexopt", "param": "risk_per_trade_pct", "value": "9", "why": "x"}]})
        after = dt.datetime(2026, 11, 24, 11, 0, tzinfo=UTC)
        with mock.patch.dict(os.environ, KEY):
            out = nightly.run(d, {"indexopt": m}, stores, after, log=lambda *_: None, client=c)
            nightly.run(d, {"indexopt": m}, stores, after, log=lambda *_: None, client=c)
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(out["check_score"], {"took": 0, "took_avg_r": None, "skipped": 1, "skipped_avg_r": 1.0})
        self.assertEqual(out["lessons"][0]["text"], "l1")
        self.assertIsNone(stores["indexopt"].read_json("params.json"))

    def test_adopts_at_most_one_change_per_cooldown(self):
        m, bars = opt_market()
        st = Store(tempfile.mkdtemp(), "indexopt")
        base, good = {"n": 100, "avg_r": 0.0, "blocks": [0] * 4}, {"n": 100, "avg_r": 0.2, "blocks": [0.2] * 4}
        days = [dt.date(2026, 1, 1)] * 30
        with mock.patch.object(nightly, "compare", lambda *a, **k: [base, good, good]):
            ch = [("partial_r", 0.7), ("max_hold_minutes", 90)]
            r1 = nightly.experiment(m, st, bars, {}, days, ch, {}, NOW, lambda *_: None)
            r2 = nightly.experiment(m, st, bars, {}, days, ch, {}, NOW + dt.timedelta(days=1), lambda *_: None)
        self.assertEqual([x["verdict"] for x in r1], ["adopted", "passed, waiting"])
        self.assertEqual({x["verdict"] for x in r2}, {"passed, waiting"})
        self.assertEqual(st.read_json("params.json")["params"], {"partial_r": 0.7})


class OptionCosts(unittest.TestCase):
    def test_real_shadow_cost_and_cost_cap(self):
        m, _ = opt_market()
        near = options.round_trip_cost_r(m, "NIFTY", 25000, 30, NOW, 0.13)
        wide = options.round_trip_cost_r(m, "NIFTY", 25000, 90, NOW, 0.13)
        self.assertGreater(near, 0.08)
        self.assertAlmostEqual(near / wide, 3, places=1)
        sig = dict(BrainRules.SIG, stop=24990.0, target=25020.0)
        p = dict(m.params, max_cost_r=0.0)
        self.assertIsNotNone(options.plan_trade(m, "NIFTY", dict(sig), NOW, 0.13, 2e5, 2e5, p, 1.0)[0])
        self.assertIsNone(options.plan_trade(m, "NIFTY", dict(sig), NOW, 0.13, 2e5, 2e5, dict(p, max_cost_r=0.05), 1.0)[0])

    def test_one_lot_locks_a_gain_and_shadow_pick_needs_the_backtest(self):
        pos = {"option": {"lots": 1, "lot": 65}, "floor": 50, "entry": 100,
               "spot": {"side": "short", "entry": 25000, "stop": 25100, "initial_stop": 25100}}
        self.assertEqual(options.after_partial(pos, {"lock_costs": True}), 0)
        self.assertEqual(pos["spot"]["stop"], 24965)
        s = Store(tempfile.mkdtemp(), "indexopt")
        for i in range(12):
            s.append("shadow.jsonl", {"date": "2026-11-%02d" % (10 + i % 5), "strategy": "orb", "r": 1.0 if i % 3 else -0.5})
        s.write_json("lab.json", {"leaderboard": [{"name": "orb", "pf": 0.7}]})
        self.assertIsNone(lab._shadow_pick(s, {"shadow_min_lab_pf": 0.9}))
        self.assertEqual(lab._shadow_pick(s, {})["pick"]["setup"], "orb")


if __name__ == "__main__":
    unittest.main()
