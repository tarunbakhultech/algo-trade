import datetime as dt
import tempfile
import unittest
from unittest import mock

from helpers import UTC
from core import engine, lab, lease, playbook, smc, team
from core.bars import Bar
from core.store import Store
from core.strategy import merged

BOOK = {"ideas": [["body", ["body", ">=", 0.1]], ["st", ["st_d", ">=", -1]]],
        "entries": [{"setup": "orb", "k": 1, "verdict": "practice"}, {"setup": "noise_band", "k": 1, "verdict": "practice"},
                    {"setup": "rsi2", "k": 1, "verdict": "practice"}], "size": [0.3, 0.6]}


def options_market():
    from test_core import IndexOptions
    return IndexOptions()._market()


def year(ret, dd=10, n=200):
    return {"return_pct": ret, "max_dd_pct": dd, "trades": n}


class Approval(unittest.TestCase):
    old = {str(y): year(-20) for y in range(2022, 2027)}

    def test_needs_every_condition(self):
        new = {str(y): year(10) for y in range(2022, 2027)}
        self.assertTrue(playbook.approve(new, self.old, new)[0])
        for bad in (dict(new, **{"2026": year(-1)}), dict(new, **{"2024": year(10, dd=20)}),
                    dict(new, **{"2024": year(10, n=20)}), dict(new, **{"2022": year(-1), "2023": year(-1)})):
            self.assertFalse(playbook.approve(bad, self.old, new)[0])
        self.assertFalse(playbook.approve(new, self.old, dict(new, **{"2026": year(-5)}))[0])  # only good after peeking

    def test_size_never_looks_at_the_exam_year(self):
        ok, deep = {"2025": year(5, 10), "2026": year(5, 90)}, {"2025": year(5, 40), "2026": year(5, 1)}
        by = {z: deep for z in playbook.SIZES}
        by[playbook.SIZES[2]] = ok
        self.assertEqual(playbook.pick_size(by), playbook.SIZES[2])
        self.assertEqual(playbook.pick_size({z: deep for z in playbook.SIZES}), playbook.SIZES[-1])

    def test_draft(self):
        s = lambda n, v, t: {"setup": n, "k": 3, "verdict": v, "before_t": t}
        st = {"confluence": {"ideas": BOOK["ideas"], "setups": [s("all", "practice", 3), s("a", "practice", 2), s("b", "rejected", 2), s("c", "rejected", 1)]}}
        self.assertEqual([e["setup"] for e in playbook.draft(st)["entries"]], ["a"])
        self.assertEqual([e["setup"] for e in playbook.draft(st, blind=True)["entries"]], ["a", "b"])


class Gate(unittest.TestCase):
    def gate(self, study=None, **state):
        m = options_market()
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "indexopt")
            if study:
                store.write_json("study.json", study)
            st = dict(engine.new_state(m), **state)
            p = dict(merged(m.params), lab_gate=True, news_monitor=False)
            return lab.gate(m, store, st, p, log=lambda *_: None), m.capital

    def study(self, days_old=1, approved=True):
        at = dt.datetime.now(UTC) - dt.timedelta(days=days_old)
        return {"at": at.isoformat(), "playbook": dict(BOOK, approved=approved)}

    def test_only_an_approved_fresh_playbook_trades(self):
        p, _ = self.gate(self.study())
        self.assertFalse(p["entries_paused"])
        self.assertEqual((p["setup"], p["risk_per_trade_pct"], p["max_trade_risk_pct"]), ("playbook", 0.3, 1.0))    # his one-lot cap
        for st in (self.study(days_old=30), self.study(approved=False), None):
            p, _ = self.gate(st)
            self.assertTrue(p["entries_paused"])
            self.assertNotEqual(p["setup"], "playbook")

    def test_no_survivor_means_watch_only(self):
        st = dict(self.study(approved=False), confluence={"ideas": BOOK["ideas"], "setups": []})
        p, _ = self.gate(st)
        self.assertTrue(p["entries_paused"])
        self.assertIn("5-year", p["pause_why"])

    def test_risk_limits_beat_the_playbook(self):
        cap = options_market().capital
        p, _ = self.gate(self.study(), equity=cap * 0.93, balance=cap * 0.93)
        self.assertTrue(p["entries_paused"])
        self.assertIn("circuit breaker", p["pause_why"])
        p, _ = self.gate(self.study(), equity=cap * 0.87, balance=cap * 0.87)
        self.assertIn("HARD STOP", p["pause_why"])
        # a new lab pass may lift the breaker, but not the hard stop
        p, _ = self.gate(self.study(), equity=cap * 0.87, balance=cap * 0.87, pool_peak=cap * 0.87)
        self.assertIn("HARD STOP", p["pause_why"])


class OwnerRules(unittest.TestCase):
    """Tarun, 29 Dec 2026: take the trade with one lot, half out in profit or after a long wait."""

    def test_one_lot_cap_is_live_only_and_never_lowers_the_trained_cap(self):
        for own, want in ((1.5, 1.5), (0.2, 0.6), (None, 0.6)):
            m = options_market()
            m.params = dict(m.params, one_lot_cap_pct=own, owner_exits={"partial_r": 1.0})
            with tempfile.TemporaryDirectory() as d:
                store = Store(d, "indexopt")
                store.write_json("study.json", {"at": dt.datetime.now(UTC).isoformat(), "playbook": dict(BOOK, approved=True)})
                p = lab.gate(m, store, engine.new_state(m), dict(merged(m.params), lab_gate=True, news_monitor=False), log=lambda *_: None)
            self.assertEqual((p["max_trade_risk_pct"], p["risk_per_trade_pct"], p["partial_r"]), (want, 0.3, 1.0))
            self.assertEqual(playbook.params(m.params, BOOK)["max_trade_risk_pct"], 0.6)   # what the training judges

    def pos(self, lots):
        return {"qty": lots * 65, "entry": 100.0, "floor": 40.0, "opened_at": "2026-12-01T10:00:00+05:30",
                "option": {"lots": lots, "lot": 65}, "spot": {"side": "long", "entry": 25000, "stop": 24900, "initial_stop": 24900}}

    def test_good_profit_sells_half_and_stops_at_the_premium_paid(self):
        from core import options
        p = {"stop_at_premium": True}
        x = self.pos(4)
        self.assertEqual(options.after_partial(x, p, 130.0), 2 * 65)
        self.assertEqual((x["option"]["lots"], x["floor"], x["spot"]["stop"]), (2, 100.0, 25000))
        x = self.pos(1)                                  # one lot cannot be halved, its stop still moves
        self.assertEqual((options.after_partial(x, p, 130.0), x["floor"]), (0, 100.0))
        x = self.pos(1)                                  # premium already below cost: no stop above the price
        options.after_partial(x, p, 95.0)
        self.assertEqual(x["floor"], 90.0)

    def test_no_fake_target_on_the_dashboard(self):
        from core import summary
        m, x = options_market(), self.pos(1)
        x.update(iv=0.13, side="long", symbol="NIFTY", stop=60.0, entry_fees=25.0, target=5000.0,
                 option=dict(x["option"], strike=25000, kind="CE", expiry="2026-12-08"))
        x["spot"]["target"] = 30000                      # 50R away: the playbook's "no target"
        g = summary._plan(m, x, {"partial_r": 1.5}, "2026-12-01T10:05:00+05:30")
        self.assertTrue(100 < g["target"] < 1000 and g["trails"] and g["if_target"] > 0)
        self.assertLess(g["if_stop"], -40 * 65)          # the premium lost, plus charges
        self.assertIsNone(summary._plan(m, x, {}, None)["target"])
        x["spot"]["target"] = 25200                      # a real target stays
        self.assertEqual(summary._plan(m, x, {}, None)["target"], 5000.0)

    def test_carry_forward_rules(self):
        from core import carry
        from markets.india.market import IST
        m, wed = options_market(), dt.date(2026, 12, 2)
        t0 = dt.datetime(2026, 12, 2, 9, 15, tzinfo=IST)
        up = [Bar(t0 + dt.timedelta(minutes=5 * i), 25000 + 4 * i, 25006 + 4 * i, 24998 + 4 * i, 25004 + 4 * i, 0) for i in range(72)]
        x = self.pos(1)
        x.update(symbol="NIFTY", features={})
        x["option"].update(expiry="2026-12-08", kind="CE")
        ask = lambda pos=x, bars=up, prem=130.0, reads={}, day=wed: carry.check(m, pos, bars, [], reads, prem, 200000, {}, day)
        self.assertTrue(ask()[0], ask()[1])
        self.assertIn("profit only", ask(bars=up[:10])[1])
        self.assertIn("weekend", ask(day=dt.date(2026, 12, 4))[1])
        self.assertIn("expires", ask(day=dt.date(2026, 12, 7))[1])
        self.assertIn("premium above", ask(prem=200.0)[1])
        self.assertIn("other way", ask(reads={"BANKNIFTY": {"bias": "bearish", "name": "BANKNIFTY"}})[1])
        carry.apply(m, x, wed)
        self.assertEqual((x["spot"]["stop"], x["nights"], x["carried_to"][:16]), (25000, 1, "2026-12-03T09:15"))
        self.assertTrue(carry.carried(x, wed) and not carry.carried(x, dt.date(2026, 12, 3)))
        self.assertIn("already", ask(day=dt.date(2026, 12, 3))[1])

    def test_news_can_only_stop_a_carry(self):
        from core import carry
        now = dt.datetime(2026, 12, 2, 9, 45, tzinfo=UTC)
        item = lambda tone, high=False: {"t": (now - dt.timedelta(hours=1)).isoformat(), "tone": tone, "high": high, "title": "x"}
        st = lambda *i, **k: dict({"news": {"ok": True, "at": now.isoformat(), "items": list(i)}}, **k)
        self.assertIsNone(carry.news_block(st(item("bullish"), item("neutral")), "long", now, {}))
        self.assertIn("leans bearish", carry.news_block(st(item("bearish")), "long", now, {}))
        self.assertIn("big news", carry.news_block(st(item("neutral", True)), "long", now, {}))
        self.assertIn("no fresh news", carry.news_block({}, "long", now, {}))
        self.assertIn("breaker", carry.news_block(st(gate={"breaker": {"at": 1}}), "long", now, {}))

    def test_replay_carries_and_sells_next_day(self):
        from test_core import IndexOptions
        from core import carry, options
        m, (bars, days) = options_market(), IndexOptions()._bars(0.6)
        p = dict(playbook.params(m.params, BOOK), max_trade_risk_pct=2.0)
        plain = options.backtest(m, bars, p, days)
        with mock.patch.object(carry, "check", side_effect=lambda m_, pos, *a: (pos.get("nights", 0) < 1 and a[-1] != days[-1], "")):
            held = options.backtest(m, bars, dict(p, carry={"min_r": 0}), days)
        over = [t for t in held if t["entry_time"][:10] != t["exit_time"][:10]]
        self.assertTrue(plain and all(t["entry_time"][:10] == t["exit_time"][:10] for t in plain))
        self.assertTrue(over)
        self.assertTrue(all(t["features"]["carried"] == 1 for t in over))

    def test_live_carry_stays_open_overnight_and_ends_next_day(self):
        from test_core import IndexOptions
        from markets.india.market import IST
        from core import carry
        m, (bars, days) = options_market(), IndexOptions()._bars(0.6)
        m.params = dict(playbook.params(m.params, BOOK), max_trade_risk_pct=2.0, carry={"min_r": 0})
        yes = lambda m_, pos, *a: (pos.get("nights", 0) < 1, "test")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(carry, "check", side_effect=yes), \
                mock.patch.object(carry, "news_block", return_value=None):
            store, seen = Store(d, "indexopt"), {}
            for day in days[-3:]:
                t = dt.datetime.combine(day, dt.time(9, 15), tzinfo=IST)
                for _ in range(77):
                    engine.tick(m, store, t, log=lambda *_: None, bars=bars)
                    t += dt.timedelta(minutes=5)
                seen[day] = store.read_json("state.json")
            held = [q for s_ in seen.values() for q in s_["positions"].values()]
            self.assertTrue(held)
            self.assertTrue(all(q["nights"] == 1 for q in held))
            over = [x for x in store.read_lines("trades.jsonl") if x["entry_time"][:10] != x["exit_time"][:10]]
            self.assertTrue(over)
            self.assertTrue(all(q["carried_on"] == day.isoformat() for day, s_ in seen.items() for q in s_["positions"].values()))
            self.assertTrue(any(c["carried"] for s_ in seen.values() for c in s_["day"].get("carry", [])))

    def test_long_wait_sells_half_once(self):
        from core import options
        p, x, t = {"wait_half_min": 60}, self.pos(3), dt.datetime.fromisoformat("2026-12-01T11:00:00+05:30")
        self.assertFalse(options.wait_due(x, p, t - dt.timedelta(minutes=5)))
        self.assertTrue(options.wait_due(x, p, t))
        self.assertFalse(options.wait_due(x, {}, t))
        self.assertEqual(options.after_partial(x, p, 90.0, "wait"), 65)
        self.assertEqual((x["option"]["lots"], x["floor"], x["spot"]["stop"]), (2, 40.0, 24900))
        self.assertFalse(options.wait_due(x, p, t))
        self.assertFalse(options.wait_due(dict(self.pos(2), partial_done=True), p, t))


class LiveTick(unittest.TestCase):
    def test_playbook_day_ends_flat_and_inside_risk(self):
        from test_core import IndexOptions
        from markets.india.market import IST
        m = options_market()
        bars, days = IndexOptions()._bars(0.6)
        m.params = playbook.params(m.params, BOOK)
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "indexopt")
            t = dt.datetime.combine(days[-1], dt.time(9, 15), tzinfo=IST)
            for _ in range(77):
                engine.tick(m, store, t, log=lambda *_: None, bars=bars)
                for pos in store.read_json("state.json")["positions"].values():
                    self.assertLessEqual(pos["features"]["risk_pct"], 0.61)
                t += dt.timedelta(minutes=5)
            trades = store.read_lines("trades.jsonl")
            self.assertTrue(trades)
            self.assertEqual(store.read_json("state.json")["positions"], {})
            self.assertTrue(all(x["features"]["setup"] in ("orb", "noise_band", "rsi2") for x in trades), trades[0]["features"])


class Structure(unittest.TestCase):
    def test_break_of_structure_up(self):
        t0, px, out = dt.datetime(2026, 12, 1, 4, tzinfo=UTC), 100.0, []
        for leg in (3, -1.5) * 6:  # rising zigzag
            for _ in range(5):
                o, px = px, px + leg / 5
                out.append(Bar(t0 + dt.timedelta(minutes=5 * len(out)), o, max(o, px) + 0.05, min(o, px) - 0.05, px, 0))
        up = smc.market_structure(out, 2)
        down = smc.market_structure([Bar(b.t, 300 - b.o, 300 - b.l, 300 - b.h, 300 - b.c, 0) for b in out], 2)
        self.assertGreater(up["trend"], 0)
        self.assertLess(down["trend"], 0)


class Lease(unittest.TestCase):
    def test_never_two_traders_and_backup_takes_over(self):
        t0 = dt.datetime(2026, 12, 24, 5, tzinfo=UTC)
        at = lambda m: t0 + dt.timedelta(minutes=m)
        with tempfile.TemporaryDirectory() as d:
            can = lambda h, m: lease.may_trade(d, h, at(m))[0]
            self.assertTrue(can("github", 0))          # no server yet: as before
            lease.note(d, "github", at(0))
            self.assertFalse(can("server", 1))         # server arrives, waits
            lease.note(d, "server", at(1), trading=False)
            self.assertFalse(can("github", 5))         # GitHub sees it and stops
            lease.note(d, "github", at(5), trading=False)
            self.assertTrue(can("server", 6))
            lease.note(d, "server", at(6))
            self.assertFalse(can("github", 10))
            self.assertTrue(can("github", 30))         # server died: backup takes over
            lease.note(d, "github", at(30))
            self.assertFalse(can("server", 31))        # and back again only after a hand-over


class ServerLoop(unittest.TestCase):
    def test_loop_waits_for_the_other_machine_and_trades_when_free(self):
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
        import run as cli
        now = dt.datetime.now(UTC)
        m = mock.Mock(options_engine=False, tz=UTC, session=lambda t: (now - dt.timedelta(hours=1), now + dt.timedelta(hours=1)))
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"ALGO_SERVER": "1"}), \
                mock.patch.object(cli, "DATA_DIR", d), mock.patch.object(cli, "get_market", lambda *a: m), \
                mock.patch.object(cli, "pool_members", lambda n: [n]), mock.patch.object(cli, "git_commit"), \
                mock.patch.object(cli, "publish"), mock.patch("core.live.push") as push, \
                mock.patch.object(cli.engine, "tick") as tick:  # push is faked: it would reach the real repo
            lease.note(d, "github", now)
            self.assertFalse(cli.cmd_loop("india", 1, 0, 5))
            tick.assert_not_called()
            lease.note(d, "github", now, trading=False)
            self.assertTrue(cli.cmd_loop("india", 1, 0, 5))
            tick.assert_called_once()
            self.assertEqual(push.call_args[0][1], "session.json")


class Publish(unittest.TestCase):
    def test_survives_someone_else_changing_the_same_file(self):
        import os
        import subprocess
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
        import run as cli
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
            git = lambda repo: (lambda *a, env=None, e=env: subprocess.run(["git", "-C", os.path.join(d, repo)] + list(a),
                                                                           capture_output=True, text=True, env=dict(e, **(env or {}))))
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", d + "/o"], check=True)
            for r in ("a", "b"):
                subprocess.run(["git", "clone", "-q", d + "/o", d + "/" + r], check=True, capture_output=True)
            write = lambda r, name, x: open(os.path.join(d, r, name), "w").write(x)
            write("a", "x.json", "1"), write("a", "code.py", "old")
            git("a")("add", "-A"), git("a")("commit", "-qm", "0"), git("a")("push", "-q", "origin", "HEAD:main")
            git("b")("pull", "-q", "origin", "main")
            write("b", "x.json", "2"), write("b", "code.py", "new")
            git("b")("commit", "-qam", "1"), git("b")("push", "-q", "origin", "HEAD:main")
            with mock.patch.object(cli, "ROOT", os.path.join(d, "a")):
                for v in ("3", "4"):
                    write("a", "x.json", v)
                    sha = cli._commit_on_main(git("a"), os.path.join(d, "a", "x.json"), "m")
                    self.assertEqual(git("a")("push", "-q", "origin", sha + ":refs/heads/main").returncode, 0)
            show = lambda f: git("o")("show", "main:" + f).stdout
            self.assertEqual((show("x.json"), show("code.py")), ("4", "new"))  # our data, their code


class PublishRoute(unittest.TestCase):
    def test_live_every_time_main_once_a_day(self):
        import json
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
        import run as cli
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "ROOT", d), mock.patch.object(cli, "DATA_DIR", d + "/data"), \
                mock.patch.dict(os.environ, {"ALGO_SERVER": "1"}), mock.patch("core.live.push", return_value=True) as live, \
                mock.patch.object(cli, "_commit_on_main", return_value="sha") as main, \
                mock.patch.object(cli.subprocess, "run", return_value=mock.Mock(returncode=0)):
            cli._BACKED_UP.clear()
            os.makedirs(d + "/dashboard/data")
            for hours, pushes in ((1, 0), (30, 1), (30, 1)):  # fresh backup, old backup, already done by this run
                with open(d + "/dashboard/data/india.json", "w") as f:
                    json.dump({"published_at": (dt.datetime.now(UTC) - dt.timedelta(hours=hours)).isoformat()}, f)
                cli.publish("indexopt")
                self.assertEqual(live.call_args[0][1], "india.json")
                self.assertEqual(main.call_count, pushes)
            self.assertEqual(live.call_count, 3)


class Team(unittest.TestCase):
    def test_roster_with_and_without_data(self):
        now = dt.datetime.now(UTC)
        names = [x["name"] for x in team.roster({}, {}, {}, now)]
        self.assertIn("Risk manager", names)
        r = {x["name"]: x for x in team.roster({"i": {"gate": {"breaker": {"at": "x"}, "dd_pct": 7}}}, {"meter": {"status": "no_key"}},
             {"i": {"at": now.isoformat(), "signals": 10, "candles": 5, "playbook": dict(BOOK, approved=True)}}, now)}
        self.assertEqual((r["Risk manager"]["state"], r["Trainer"]["state"], r["Strategist (AI)"]["state"]), ("stop", "ok", "off"))


if __name__ == "__main__":
    unittest.main()
