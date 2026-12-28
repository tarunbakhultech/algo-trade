import datetime as dt
import json
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401  (puts the repo root on the path)
from core import claude_api, live, nightdesk
from core.bars import Bar
from core.store import Store
from core.strategy import DEFAULT_PARAMS, _lab_setup
from markets.india.market import IST

UTC = dt.timezone.utc


def market():
    from test_core import IndexOptions
    return IndexOptions()._market()


def candles():
    from test_core import IndexOptions
    return IndexOptions()._bars(0.6)   # six sessions, the last one is Monday 30 Nov 2026


def ist(*a):
    return dt.datetime(*a, tzinfo=IST).astimezone(UTC)


class Desk(unittest.TestCase):
    def setUp(self):
        live.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        m = market()
        self.bars, self.days = candles()
        m.fetch_all = lambda syms, now, days=5: {k: [b for b in v if b.t < now] for k, v in self.bars.items()}
        m.fetch_minutes = lambda *a: []
        self.m, self.pushed = m, []
        self.desk = nightdesk.Desk(self.tmp.name, {"indexopt": m}, log=lambda *_: None, push=self.pushed.append)

    def test_stays_out_of_the_way_during_the_session(self):
        for h, mi, off in ((8, 30, True), (8, 45, False), (12, 0, False), (15, 41, False), (15, 50, True)):
            self.assertEqual(nightdesk.off_hours(self.m, ist(2026, 12, 1, h, mi)), off, (h, mi))
        self.assertTrue(nightdesk.off_hours(self.m, ist(2026, 12, 5, 12, 0)))       # Saturday
        self.assertIsNone(self.desk.step(ist(2026, 12, 1, 12, 0)))
        self.assertEqual(self.pushed, [])

    def test_levels_after_the_close_and_again_at_eight(self):
        d, night = self.desk, ist(2026, 11, 30, 18, 0)
        self.assertTrue(d.prep_due(night))
        d.do_prep(night)
        p = d.store.read_json("prep.json")
        self.assertEqual(p["for"], "2026-12-01")
        c = next(x for x in p["charts"] if x["symbol"] == "NIFTY")
        y = [b for b in self.bars["NIFTY"] if b.t.astimezone(IST).date() == self.days[-1]]
        self.assertEqual((c["pdh"], c["pdl"]), (round(max(b.h for b in y), 2), round(min(b.l for b in y), 2)))
        up, dn = c["setups"]
        self.assertTrue(up["wrong"] < up["level"] < up["goal"] and dn["wrong"] > dn["level"] > dn["goal"])
        self.assertFalse(d.prep_due(night + dt.timedelta(hours=2)))
        self.assertFalse(d.prep_due(ist(2026, 12, 1, 7, 55)))
        self.assertTrue(d.prep_due(ist(2026, 12, 1, 8, 1)))
        with mock.patch.object(d, "morning_plan") as plan:
            d.do_prep(ist(2026, 12, 1, 8, 1))
            plan.assert_called_once()
        self.assertFalse(d.prep_due(ist(2026, 12, 1, 8, 25)))
        self.assertTrue(d.plan_due(ist(2026, 12, 1, 8, 25)))       # no plan yet: ask again
        self.assertFalse(d.plan_due(night))
        Store(self.tmp.name, "claude").write_json("live.json", {"plan": {"date": "2026-12-01"}})
        self.assertFalse(d.plan_due(ist(2026, 12, 1, 8, 25)))
        doc = json.loads(json.dumps(self.pushed[-1], default=str))
        self.assertEqual(doc["mode"], "desk")
        self.assertEqual(doc["next_open"][:10], "2026-12-01")

    def test_waiting_follows_the_level(self):
        prep = {"for": "2026-12-01", "charts": [{"symbol": "NIFTY", "atr": 10, "setups": [{"side": "long", "level": 100}]}]}
        now = ist(2026, 12, 1, 11, 0)
        state = lambda *closes: nightdesk.track(prep, {"NIFTY": {"day_start": 0, "bars": [[0, 0, 0, 0, c] for c in closes]}}, now, IST)[0]["state"]
        self.assertEqual([state(50), state(95), state(95, 120), state(95, 120, 103), state(120, 97)],
                         ["far", "near", "broken", "retest", "failed"])
        self.assertIsNone(nightdesk.track(prep, {}, ist(2026, 12, 2, 11, 0), IST))

    def test_a_failing_job_is_not_repeated_at_once(self):
        now = ist(2026, 11, 28, 12, 0)
        self.desk.do_prep = mock.Mock(side_effect=RuntimeError("no data"))
        with mock.patch.object(nightdesk.news, "fetch_query", side_effect=OSError("down")), \
                mock.patch.object(nightdesk.cues, "fetch", return_value=[]), mock.patch.object(nightdesk.whatif, "run", side_effect=OSError("down")), \
                mock.patch.object(self.desk, "do_read"), mock.patch.object(self.desk, "do_test"):
            self.assertEqual([self.desk.step(now) for _ in range(6)], ["prep", "whatif", "news", "read", "test", None])

    def test_what_if_replays_the_skipped_signals(self):
        from core import playbook, whatif
        from test_playbook import BOOK
        m, day = self.m, self.days[-1]
        p = playbook.params(whatif.effective_params(m, Store(self.tmp.name, "indexopt")), BOOK)

        def signal(sym, bars, hist, *_):       # one at the 6th bar and one at the 20th, in NIFTY only
            if sym != "NIFTY" or len(bars) not in (6, 20):
                return None
            c = bars[-1].c
            return {"symbol": sym, "side": "long", "entry": c, "stop": c * 0.997, "target": c * 1.05, "features": {"setup": "orb"},
                    "bar_time": (bars[-1].t + dt.timedelta(minutes=5)).isoformat()}
        patch = mock.patch.object(whatif, "find_signal", side_effect=signal)
        patch.start()
        self.addCleanup(patch.stop)
        rows = whatif.replay_day(m, self.bars, p, day)
        self.assertEqual([r["counts"] for r in rows], [True, False])     # each index trades once a day
        first = rows[0]
        self.assertTrue(first["counts"] and first["pnl"] is not None and first["risk"] > 0)
        said = [{"symbol": first["symbol"], "t": first["t"], "side": first["side"], "setup": "x", "decision": "skipped", "why": "no strike fits the risk limit"}]
        again = whatif.replay_day(m, self.bars, p, day, said)
        self.assertEqual((again[0]["why"], again[0]["taken"], again[0]["pnl"]), ("no strike fits the risk limit", False, first["pnl"]))
        ts = [r["symbol"] for r in rows if r["counts"]]
        self.assertEqual(len(ts), len(set(ts)))
        t = whatif.total(rows)
        self.assertEqual((t["all"]["n"], t["all"]["pnl"]), (1, first["pnl"]))
        self.assertEqual(t["rules"]["n"], int(any(r["fits"] for r in rows)))

    def test_whatif_waits_for_the_close_and_runs_once(self):
        d = self.desk
        self.assertEqual(d.last_session(ist(2026, 12, 1, 15, 35)), "2026-11-30")
        self.assertEqual(d.last_session(ist(2026, 12, 1, 15, 45)), "2026-12-01")
        self.assertTrue(d.whatif_due(ist(2026, 12, 1, 15, 45)))
        d.store.write_json("whatif.json", {"date": "2026-12-01"})
        self.assertFalse(d.whatif_due(ist(2026, 12, 1, 23, 0)))

    def test_the_brief_comes_after_the_levels(self):
        d, night = self.desk, ist(2026, 11, 30, 18, 0)
        ans = {"headline": "h", "outlook": "unclear", "world": "w", "indices": [], "risks": [], "lesson": ""}
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": ""}), \
                mock.patch.object(claude_api, "ask", return_value=(ans, None)) as ask:
            self.assertFalse(d.brief_due(night))
            d.do_prep(night)
            self.assertTrue(d.brief_due(night))
            d.do_brief(night)
            self.assertEqual(ask.call_args.args[1], "brief")
            self.assertTrue(claude_api.fits(ans, nightdesk.BRIEF_SCHEMA))
            self.assertFalse(d.brief_due(night + dt.timedelta(hours=8)))
        self.assertEqual(d.document(night)["brief"]["for"], "2026-12-01")

    def test_world_quotes_are_used_only_while_fresh(self):
        from core import cues
        meta = {"chart": {"result": [{"meta": {"regularMarketPrice": 101, "regularMarketTime": 1796000000}, "indicators": {"quote": [{"close": [98, None, 100, 101]}]}}]}}
        with mock.patch.object(cues.http, "get", side_effect=[meta, OSError("down")] + [meta] * 20):
            q = cues.fetch(lambda *_: None)
        self.assertEqual((len(q), q[0]["chg_pct"]), (len(cues.WATCH) - 1, 1.0))
        now = ist(2026, 12, 1, 8, 0)
        self.desk.store.write_json("cues.json", {"at": now.isoformat(), "items": q})
        self.assertIsNotNone(cues.recent(self.desk.store, now + dt.timedelta(hours=1)))
        self.assertIsNone(cues.recent(self.desk.store, now + dt.timedelta(hours=20)))

    def test_old_market_test_is_counted_and_changes_nothing(self):
        d = self.desk
        res = lambda r: {"n": 100, "avg_r": r, "blocks": [r] * 4}
        d.save(test_no=1)      # an index turn
        many = [dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(90)]
        with mock.patch.object(nightdesk.nightly, "compare", return_value=[res(0.0), res(0.1)]), \
                mock.patch.object(nightdesk.backtest, "_days", return_value=many), \
                mock.patch.object(d, "window", return_value=many[0]):
            d.do_test(ist(2026, 11, 28, 12, 0))
        self.assertEqual(len(d.board()), 1)
        self.assertEqual((d.board()[0]["won"], d.board()[0]["ready"]), (1, False))
        self.assertIsNone(Store(self.tmp.name, "indexopt").read_json("params.json"))

    def test_a_change_meets_a_new_stretch_every_time(self):
        d, now = self.desk, ist(2026, 11, 28, 12, 0)
        d.save(queue=[{"market": "indexopt", "param": "partial_r", "value": 1.5, "why": "x"}] * 4)
        with mock.patch.object(d, "window", side_effect=d.window) as window, \
                mock.patch.object(self.m, "fetch_all", side_effect=OSError("down")):
            for _ in range(4):
                d.save(test_no=1)
                self.assertRaises(OSError, d.do_test, now)
        self.assertEqual([c.args[0] for c in window.call_args_list], [0, 1, 2, 3])

    def test_only_wide_wins_reach_the_audit(self):
        rows = lambda wins, n: [{"market": "indexopt", "param": "partial_r", "to": 1.5, "era": str(i), "better": i < wins,
                                 "before": 0.0, "after": 0.05 if i < wins else -0.05, "trades": 100} for i in range(n)]
        self.assertTrue(nightdesk.scoreboard(rows(7, 8))[0]["ready"])
        self.assertFalse(nightdesk.scoreboard(rows(6, 8))[0]["ready"])
        self.assertFalse(nightdesk.scoreboard(rows(5, 5))[0]["ready"])
        self.assertEqual(nightdesk.scoreboard(rows(1, 1) * 9)[0]["rounds"], 1)   # the same stretch counts once

    def test_windows_spread_over_the_years(self):
        now = ist(2026, 12, 26, 12, 0)
        w = [nightdesk.Desk.window(k, now) for k in range(18)]
        self.assertGreaterEqual(len(set(w)), 17)
        self.assertTrue(all(nightdesk.FIRST_DAY <= x < dt.date(2026, 9, 25) for x in w))

    def test_reading_keeps_its_place_and_queues_only_listed_tests(self):
        d, now = self.desk, ist(2026, 11, 28, 12, 0)
        d._texts = {no: "x" * 30000 for no, _, _ in nightdesk.BOOKS}
        ans = {"topic": "Sabar", "learned": "note", "useful": True, "test_market": "indexopt", "test_param": "partial_r", "test_value": "1.5"}
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": ""}), \
                mock.patch.object(claude_api, "ask", return_value=(ans, None)) as ask:
            d.do_read(now)
            ask.return_value = (dict(ans, test_param="risk_per_trade_pct", test_value="5"), None)
            d.do_read(now)
            ask.return_value = (None, "timeout")
            d.do_read(now)
        s = d.state()
        self.assertEqual((s["read_no"], len(s["pages"])), (2, 2))
        self.assertEqual([q["param"] for q in s["queue"]], ["partial_r"])
        self.assertEqual(len(d.store.read_lines("notes.jsonl")), 2)


class Form(unittest.TestCase):
    def test_a_good_reading_note_fits(self):
        good = {"topic": "a", "learned": "b", "useful": False, "test_market": "", "test_param": "", "test_value": ""}
        self.assertTrue(claude_api.fits(good, nightdesk.READ_SCHEMA))
        self.assertFalse(claude_api.fits(dict(good, useful="no"), nightdesk.READ_SCHEMA))


class Alert(unittest.TestCase):
    def test_gemini_alert(self):
        now = dt.datetime(2026, 12, 28, 6, 0, tzinfo=UTC)
        row = lambda ok, err=None, m=0: {"t": (now - dt.timedelta(minutes=m)).isoformat(), "model": "gemini-x", "ok": ok, "err": err, "kind": "check"}
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": ""}):
            f = lambda *r: claude_api.gemini_alert(list(r), now)
            self.assertIsNone(f())
            self.assertIsNone(f(row(False, "timeout", 9), row(False, "timeout", 5)))
            self.assertIsNone(f(row(False, "timeout", 9), row(False, "timeout", 5), row(True)))
            self.assertEqual(f(row(False, "x", 9), row(False, "x", 5), row(False, "rate limited"))["why"], "rate limited")
            self.assertTrue(f(row(False, "key rejected")))
            self.assertIsNone(f(*[row(False, "timeout", 3000)] * 3))
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": "c"}):
            self.assertIsNone(claude_api.gemini_alert([row(False, "key rejected")], now))


class LevelRetest(unittest.TestCase):
    def test_break_then_retest(self):
        t = dt.datetime(2026, 11, 27, 9, 15, tzinfo=IST)
        y = [Bar(t + dt.timedelta(minutes=5 * i), 95, 100, 90, 95, 1) for i in range(75)]
        t += dt.timedelta(days=3)
        mk = lambda rows: [Bar(t + dt.timedelta(minutes=5 * i), *r, 1) for i, r in enumerate(rows)]
        run = lambda rows: _lab_setup("level_retest", mk(rows), y + mk(rows), dict(DEFAULT_PARAMS), 97, 1, 1, 4, len(rows) * 5)
        start = [(96, 98, 95, 97), (97, 99, 96, 98), (98, 105, 98, 104), (104, 106, 102, 103)]
        got = run(start + [(101, 105, 100.5, 104)])
        self.assertEqual(got[0], "long")
        self.assertFalse(run(start + [(103, 107, 102.9, 106)]) or None)   # never came back to the level


if __name__ == "__main__":
    unittest.main()
