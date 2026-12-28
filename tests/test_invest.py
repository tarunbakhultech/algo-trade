import datetime as dt
import json
import os
import random
import unittest

import helpers  # noqa: F401  (puts the repo root on the path)
from invest import ai, allocate, bot, company, control, costs, groww, ipo

UTC = dt.timezone.utc
CFG = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config", "invest.json")))
RULE = {"sig": "near high", "frac": 0.5, "hold": 20, "stop": 5.0, "r": 2.0, "slots": 2}
NOW = dt.datetime(2026, 12, 28, 4, 30, tzinfo=UTC)      # Monday 10:00 IST


def pick(s="AAA", close=100.0, kind="leader", **kw):
    return dict({"symbol": s, "name": s, "key": "NSE_EQ|" + s, "kind": kind, "close": close, "atr": 0.02, "score": 70, "sector": None,
                 "stop_pct": 12.0, "target_pct": None, "mtf": True, "why": "", "risk": ""}, **kw)


def plan(*buy, sell=None):
    return {"made": "2026-12-26T12:00:00+00:00", "for": "2026-12-28", "buy": list(buy), "sell": sell or {}}


def ctl(**kw):
    return dict(control.start(CFG["defaults"]), **kw)


def candle(px, now=NOW, lo=None, hi=None, o=None):
    return [now.isoformat(timespec="seconds"), o or px, hi or px, lo or px, px]


class Money(unittest.TestCase):
    def test_charges_match_the_published_table(self):
        self.assertAlmostEqual(costs.charge("buy", 10000) + costs.charge("sell", 10000), 69.4, delta=1)
        self.assertAlmostEqual(costs.interest(20000, 30), 246, delta=1)

    def test_split_of_money_never_breaks_its_limits(self):
        rnd = random.Random(7)
        for _ in range(500):
            eq, lever = rnd.uniform(3000, 300000), rnd.choice([1, 2, 3, 4])
            picks = [pick("S%d" % i, price=rnd.uniform(5, 6000), atr=rnd.uniform(.01, .08), score=rnd.uniform(0, 100), mtf=rnd.random() < .7,
                          penny=rnd.random() < .3, sector=rnd.choice(["a", "b", None])) for i in range(20)]
            out = allocate.plan(eq, eq, {}, picks, lever)
            book, by = eq * lever, {p["symbol"]: p for p in picks}
            self.assertLessEqual(sum(o["value"] for o in out), book * 0.99 + 1)
            self.assertLessEqual(len(out), 8)
            for o in out:
                self.assertLessEqual(o["value"], book * allocate.MAX_SHARE + 1)
            self.assertLessEqual(sum(o["value"] for o in out if by[o["symbol"]]["penny"]), book * allocate.PENNY_SHARE + 1)
            self.assertLessEqual(sum(o["value"] for o in out if not by[o["symbol"]]["mtf"]), eq + 1)

    def test_all_money_is_used_when_shares_are_cheap(self):
        out = allocate.plan(20000, 20000, {}, [pick(s, price=50.0) for s in "ABCDEF"], 1)
        self.assertEqual(len(out), 3)
        self.assertGreater(sum(o["value"] for o in out), 19300)


class Account(unittest.TestCase):
    def setUp(self):
        self.st = bot.new_state(CFG, NOW)

    def run_tick(self, pl, c, bars, now=NOW, history=lambda s, d: None, rule=None):
        return bot.tick(self.st, pl, c, bars, now, history, rule)

    def test_auto_on_buys_without_asking(self):
        self.run_tick(plan(pick()), ctl(), {"AAA": [candle(100)]})
        self.assertIn("AAA", self.st["positions"])
        self.assertEqual(self.st["cards"], {})

    def test_auto_off_waits_for_yes(self):
        c = ctl(auto_buy=False)
        self.run_tick(plan(pick()), c, {"AAA": [candle(100)]})
        self.run_tick(plan(pick()), c, {"AAA": [candle(100)]})
        self.assertEqual(self.st["positions"], {})
        self.assertEqual(len(self.st["cards"]), 1)
        cid = next(iter(self.st["cards"]))
        c["decisions"] = {cid: "yes"}
        self.run_tick(plan(pick()), c, {"AAA": [candle(100.5)]})
        self.assertIn("AAA", self.st["positions"])

    def test_no_means_no_for_the_day(self):
        c = ctl(auto_buy=False)
        self.run_tick(plan(pick()), c, {"AAA": [candle(100)]})
        c["decisions"] = {next(iter(self.st["cards"])): "no"}
        for _ in range(3):
            self.run_tick(plan(pick()), c, {"AAA": [candle(100)]})
        self.assertEqual((len(self.st["cards"]), self.st["positions"]), (1, {}))

    def test_a_yes_for_an_old_price_is_asked_again(self):
        c = ctl(auto_buy=False)
        self.run_tick(plan(pick()), c, {"AAA": [candle(100)]})
        c["decisions"] = {next(iter(self.st["cards"])): "yes"}
        self.run_tick(plan(pick()), c, {"AAA": [candle(103)]})
        self.assertEqual(self.st["positions"], {})
        new = [k for k, x in self.st["cards"].items() if x["status"] == "open"]
        self.assertEqual(len(new), 1)
        c["decisions"][new[0]] = "yes"
        self.run_tick(plan(pick()), c, {"AAA": [candle(103)]})
        self.assertIn("AAA", self.st["positions"])

    def test_stop_loss_works_with_everything_off(self):
        self.run_tick(plan(pick()), ctl(), {"AAA": [candle(100)]})
        later = NOW + dt.timedelta(minutes=5)
        self.run_tick(plan(pick()), ctl(auto_buy=False, auto_sell=False, stop_all=True), {"AAA": [candle(100), candle(86, later, lo=85)]}, later)
        self.assertEqual(self.st["positions"], {})
        self.assertEqual(self.st["trades"][0]["why"], "stop")
        self.run_tick(plan(pick()), ctl(), {"AAA": [candle(100), candle(86, later)]}, later + dt.timedelta(minutes=5))
        self.assertEqual(self.st["positions"], {}, "not bought straight back")

    def test_sales_ask_when_auto_sell_is_off(self):
        self.run_tick(plan(pick()), ctl(), {"AAA": [candle(100)]})
        nxt = NOW + dt.timedelta(days=1)
        pl = dict(plan(sell={"AAA": "momentum kam"}), made="2026-12-28T12:00:00+00:00")
        pl["for"] = "2026-12-29"
        c = ctl(auto_sell=False)
        self.run_tick(pl, c, {"AAA": [candle(101, nxt)]}, nxt)
        self.assertIn("AAA", self.st["positions"])
        c["decisions"] = {"S-2026-12-29-AAA": "yes"}
        self.run_tick(pl, c, {"AAA": [candle(101, nxt)]}, nxt)
        self.assertEqual(self.st["positions"], {})

    def test_top_up_counts_once_and_is_not_profit(self):
        c = ctl(deposits=[{"id": "d1", "amount": 7500}])
        for _ in range(3):
            self.run_tick(None, c, {})
        self.assertEqual(self.st["cash"], 27500)
        self.assertEqual(self.st["curve"][-1][1], 1.0)

    def test_bonus_issue_is_not_a_loss(self):
        self.run_tick(plan(pick()), ctl(), {"AAA": [candle(100)]})
        p = self.st["positions"]["AAA"]
        p["last_close"], p["last_date"], q = 100.0, "2026-12-28", p["qty"]
        nxt = NOW + dt.timedelta(days=1)
        self.run_tick(None, ctl(), {"AAA": [candle(50, nxt)]}, nxt)             # old price not known yet: wait
        self.assertEqual(p["qty"], q)
        self.run_tick(None, ctl(), {"AAA": [candle(50, nxt)]}, nxt, lambda s, d: 50.0)
        self.assertEqual((p["qty"], round(p["stop"], 1)), (2 * q, 44.0))

    def test_mtf_borrows_and_pays_interest(self):
        pl = dict(plan(*[pick(s, 50.0) for s in "ABCDE"]), quick=[pick("Q", 40.0, "quick", target_pct=20.0)])
        px = {s: [candle(50)] for s in "ABCDE"}
        bot.tick(self.st, pl, ctl(), dict(px, Q=[candle(40)]), NOW, rule=RULE)
        q = self.st["positions"]["Q"]
        self.assertTrue(q["mtf"])
        self.assertFalse(any(p["mtf"] for s, p in self.st["positions"].items() if s != "Q"))
        self.assertLess(self.st["cash"], -4000)
        self.assertGreaterEqual(self.st["cash"], -20000 * RULE["frac"] - 100)
        self.assertNotIn("Q", bot.preview(self.st, pl, ctl(), NOW, RULE))        # not bought twice
        c0 = self.st["cash"]
        self.run_tick(None, ctl(), {}, NOW + dt.timedelta(days=1))
        self.assertAlmostEqual(c0 - self.st["cash"], costs.interest(-c0), places=4)

    def test_mtf_closes_when_the_plan_says_so_and_never_without_a_rule(self):
        pl = dict(plan(), quick=[pick("Q", 40.0, "quick")])
        bot.tick(self.st, pl, ctl(), {"Q": [candle(40)]}, NOW)
        self.assertEqual(self.st["positions"], {})
        self.st["cash"] = 200.0
        self.st["positions"]["M"] = dict(name="M", key="M", qty=198, entry=100.0, stop=70.0, k=.3, top=100.0, target=None, last=100.0, mtf=False, fee=0, kind="leader",
                                         quick=0.0, sector=None, penny=False, why="", since="2026-12-20T05:00:00+00:00", last_close=None, last_date=None)
        bot.tick(self.st, pl, ctl(), {"Q": [candle(40)]}, NOW, rule=RULE)
        self.assertIn("Q", self.st["positions"])
        nxt = NOW + dt.timedelta(days=1)
        bot.tick(self.st, {"made": nxt.isoformat(), "for": nxt.date().isoformat(), "buy": [], "sell": {"Q": "x"}}, ctl(), {"Q": [candle(41, nxt)]}, nxt, rule=RULE)
        self.assertNotIn("Q", self.st["positions"])
        self.assertGreater(self.st["cash"], 0)

    def test_random_market_keeps_the_books_straight(self):
        rnd = random.Random(3)
        px = {s: rnd.uniform(20, 900) for s in "ABCDEFGH"}
        now, tot = NOW, 0
        for day in range(60):
            now = NOW + dt.timedelta(days=day)
            px = {s: v * rnd.uniform(.93, 1.075) for s, v in px.items()}
            pl = dict(plan(*[pick(s, v) for s, v in px.items()]), made=(now - dt.timedelta(hours=14)).isoformat())
            pl["for"] = now.date().isoformat()
            self.run_tick(pl, ctl(), {s: [candle(v, now, lo=v * .98)] for s, v in px.items()}, now, rule=rnd.choice([None, RULE, dict(RULE, frac=1.0)]))
            money = self.st["put_in"] + sum(t["pnl"] for t in self.st["trades"]) + sum(
                p["qty"] * (p["last"] - p["entry"]) - p["fee"] for p in self.st["positions"].values())
            tot = money - bot.equity(self.st)
            self.assertGreaterEqual(tot, -1)     # the difference is the MTF interest
        self.assertLess(tot, 3000)


class Preview(unittest.TestCase):
    def test_the_list_shows_what_the_bot_then_buys(self):
        now = dt.datetime(2026, 12, 28, 5, tzinfo=dt.timezone.utc)
        pk = lambda s, c: {"symbol": s, "name": s, "key": s, "kind": "leader", "close": c, "atr": .03, "score": 80, "sector": s, "mtf": True, "stop_pct": 20.0, "target_pct": None}
        pl = {"for": "2026-12-28", "made": "2026-12-26T00:00:00+00:00", "buy": [pk("A", 100.0), pk("B", 900.0), pk("C", 2500.0), pk("D", 50.0)], "sell": {}}
        st, c = bot.new_state(CFG, now), ctl(auto_buy=True)
        want = bot.preview(st, pl, c, now)
        t = (now - dt.timedelta(minutes=1)).isoformat(timespec="seconds")
        bot.tick(st, pl, c, {p["symbol"]: [[t] + [p["close"]] * 4] for p in pl["buy"]}, now)
        self.assertTrue(want)
        self.assertEqual({s: o["qty"] for s, o in want.items()}, {s: p["qty"] for s, p in st["positions"].items()})
        self.assertEqual(bot.preview(bot.new_state(CFG, now), pl, ctl(stop_all=True), now), {})


    def test_the_suggested_top_up_really_buys_that_share(self):
        now = dt.datetime(2026, 12, 28, 5, tzinfo=dt.timezone.utc)
        buys = [pick(s, 100.0, sector=s, news_points=n) for s, n in zip("ABCDEF", (10, 10, 10, 4, 15, 10))]
        st, c = bot.new_state(CFG, now), ctl()
        bot.tick(st, plan(*buys), c, {p["symbol"]: [[(now - dt.timedelta(minutes=1)).isoformat(timespec="seconds")] + [100.0] * 4] for p in buys}, now)
        have = set(st["positions"])
        g = bot.suggest(st, plan(*buys), c, now)
        self.assertNotIn(g["symbol"], have)
        for add, there in ((g["amount"] - 1000, False), (g["amount"], True)):
            _, orders = bot.wanted(dict(st, cash=st["cash"] + add), plan(*buys), {p["symbol"]: 100.0 for p in buys}, now)
            self.assertEqual(g["symbol"] in {o["symbol"] for o in orders}, there)
        self.assertIsNone(bot.suggest(st, plan(*buys), ctl(stop_all=True), now))


class Watch(unittest.TestCase):
    def test_a_skipped_evening_scan_is_started_once(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
        from run import missed, slot
        invest_due = lambda runs, now: bool(slot("invest", now)) and missed(runs, slot("invest", now)[0])
        self.assertIsNone(slot("lab", dt.datetime(2026, 12, 28, 5, 36, tzinfo=UTC)))          # the market is open
        self.assertEqual(slot("study", dt.datetime(2026, 12, 26, 9, tzinfo=UTC))[0].hour, 8)   # Saturday
        at = lambda h, m=0: dt.datetime(2026, 12, 28, h, m, tzinfo=UTC)
        run = lambda t, s="completed", c="success": {"created_at": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": s, "conclusion": c}
        self.assertFalse(invest_due([], at(12)))
        self.assertTrue(invest_due([run(at(4))], at(14)))
        self.assertFalse(invest_due([run(at(13, 11))], at(14)))
        self.assertFalse(invest_due([run(at(13, 30), "in_progress", None)], at(14)))
        self.assertTrue(invest_due([run(at(13, 30), c="failure")], at(15)))
        self.assertFalse(invest_due([run(at(13, 30), c="failure")] * 3, at(15)))
        self.assertFalse(invest_due([], at(14) - dt.timedelta(days=1)))      # Sunday


class Today(unittest.TestCase):
    def test_the_evening_scan_gets_todays_candle(self):
        from invest import data
        def get(path, **k):
            return {"data": {"candles": [["2026-12-28T00:00:00+05:30", 10, 12, 9, 11, 500, 0]]}}
        old = dt.date(2026, 12, 24).toordinal()
        fresh = lambda: {"A": [[old, 1, 1, 1, 1, 1]], "B": [[old + 4, 1, 1, 1, 1, 1]]}
        at = lambda h, d=28: dt.datetime(2026, 12, d, h, 0, tzinfo=UTC)
        rows = fresh()
        self.assertEqual(data.add_today(rows, {"A": "a", "B": "b"}, at(8), get=get), 0)           # market still open
        self.assertEqual(data.add_today(rows, {"A": "a", "B": "b"}, at(13), get=get, log=lambda *_: 0), 1)
        self.assertEqual((rows["A"][-1], len(rows["B"])), ([old + 4, 10, 12, 9, 11, 500], 1))
        rows = fresh()                                                                            # a holiday returns an older day
        self.assertEqual(data.add_today(rows, {"A": "a"}, at(13, 29), get=get, log=lambda *_: 0), 0)


class Around(unittest.TestCase):
    def issue(self, n, title, login="tarunbakhultech", app=None):
        return {"number": n, "title": title, "user": {"login": login, "type": "User"}, "performed_via_github_app": app}

    def test_only_the_owners_own_taps_count(self):
        rows = [self.issue(9, "bot auto_sell off", login="stranger"), self.issue(8, "bot auto_sell off", app={"id": 1}), dict(self.issue(7, "bot auto_sell off"), pull_request={}),
                self.issue(6, "bot auto_buy off"), self.issue(5, "bot auto_buy on"), self.issue(4, "bot fund 5000"), self.issue(3, "please bot auto_sell off"),
                self.issue(2, "bot yes B-2026-12-28-M&M"), self.issue(1, "bot gmp abc-limited-ipo 25.5")]
        c, ok = control.read(CFG, None, get=lambda repo: rows)
        self.assertTrue(ok)
        self.assertEqual((c["auto_buy"], c["auto_sell"], c["seen"]), (False, True, 6))
        self.assertEqual((c["decisions"], c["gmp"]), ({"B-2026-12-28-M&M": "yes"}, {"abc-limited-ipo": 25.5}))
        self.assertEqual(c["deposits"], [{"id": "issue-4", "amount": 5000.0}])
        again, _ = control.read(CFG, c, get=lambda repo: rows)      # the same list twice changes nothing
        self.assertEqual(again, c)

    def test_a_failed_read_never_turns_auto_on(self):
        def down(repo):
            raise OSError("no network")
        last = dict(control.start(CFG["defaults"]), auto_buy=False)
        self.assertEqual(control.read(CFG, last, get=down), (last, False))
        c, _ = control.read(CFG, None, get=down)
        self.assertEqual((c["auto_buy"], c["auto_sell"]), (False, False))

    def test_company_points(self):
        h = lambda c, *v: {"category": c, "history": [{"period": p, "value": x} for p, x in zip(("Mar 2026", "Mar 2025"), v)]}
        good = {"ratios": [{"name": "ROCE", "company_value": "24%", "sector_value": "15%"}], "year": {"income_statement": [h("revenue", 120, 100), h("net_profit", 30, 20)]}}
        bad = {"year": {"income_statement": [h("revenue", 80, 100), h("net_profit", -5, -2)]}, "holders": [h("promoters", 40, 48)]}
        t = dt.date(2026, 12, 26)
        g, b = company.judge(good, 100, t), company.judge(bad, 100, t)
        self.assertGreater(g["points"], b["points"])
        self.assertEqual(len(b["flags"]), 2)
        self.assertIsNone(company.judge({}, 100, t)["points"])

    def test_dividend_yield_counts_one_year(self):
        a = [{"name": "Dividend", "amount": 5.5, "event_details": [{"name": "Ex dividend date", "value": d}]} for d in ("14 Aug 2026", "14 Aug 2025")]
        self.assertEqual(company.dividend_yield(a, 100, dt.date(2026, 12, 26)), 5.5)

    def test_ai_cannot_invent_numbers(self):
        self.assertTrue(ai.honest("profit rose 24%", "yearly profit +24%"))
        self.assertFalse(ai.honest("profit rose 80%", "yearly profit +24%"))

    def test_ipo_rule(self):
        self.assertEqual([ipo.verdict(45, 22, True), ipo.verdict(45, None, True), ipo.verdict(3, 40, True)], ["apply", "watch", "skip"])

    def test_groww_refuses_orders_and_repeats_reference(self):
        self.assertEqual(groww.totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59), "287082")   # RFC 6238 example
        with self.assertRaises(groww.GrowwError):
            groww.Groww(live=True).order("BUY", "AAA", 1, 100, "x")
        r = groww.reference("B", "2026-12-28", "AAA")
        self.assertEqual(r, groww.reference("B", "2026-12-28", "AAA"))
        self.assertTrue(8 <= len(r) <= 20 and r.isalnum())


class Ai(unittest.TestCase):
    PICK = {"symbol": "ABC", "name": "Abc", "kind": "leader", "chart_facts": ["6 mahine +40%"], "company": {"facts": []}, "news": []}

    def run_ask(self, *answers):
        left, calls = list(answers), []

        def ask(*a, **k):
            calls.append(1)
            return left.pop(0)
        return ai.review("x", [self.PICK], None, ask=ask, wait=0), len(calls)

    def test_a_busy_ai_is_asked_again(self):
        good = {"stocks": [{"symbol": "ABC", "news_points": 14, "block": False, "why": "6 mahine +40%", "risk": "r"}]}
        (out, err), n = self.run_ask((None, "HTTP 503"), (good, None))
        self.assertEqual((out["ABC"]["news_points"], err, n), (14, None, 2))

    def test_it_gives_up_after_three_tries_and_never_repeats_a_refusal(self):
        self.assertEqual(self.run_ask(*[(None, "timeout")] * 3), (({}, "timeout"), 3))
        self.assertEqual(self.run_ask((None, "key rejected")), (({}, "key rejected"), 1))
