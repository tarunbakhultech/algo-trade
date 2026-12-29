import datetime as dt
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401  (puts the repo root on the path)
from core import live


def git(where, *a):
    return subprocess.run(["git", "-C", where] + list(a), capture_output=True, text=True, check=True).stdout.strip()


class Feed(unittest.TestCase):
    def setUp(self):
        live.reset()

    def test_repeats_are_written_once_and_the_feed_stays_short(self):
        live.say("news", "same")
        live.say("news", "same")
        self.assertEqual(len(live.STATE["feed"]), 1)
        for i in range(200):
            live.say("data", "line %d" % i)
        self.assertEqual(len(live.STATE["feed"]), live.KEEP)

    def test_real_ticks_fill_the_desks(self):
        from test_core import IndexOptions
        from test_playbook import BOOK, options_market
        from core import engine, playbook
        from core.store import Store
        from markets.india.market import IST
        m = options_market()
        bars, days = IndexOptions()._bars(0.6)
        m.params = playbook.params(m.params, BOOK)
        with tempfile.TemporaryDirectory() as d:
            store = Store(d, "indexopt")
            t = dt.datetime.combine(days[-1], dt.time(9, 15), tzinfo=IST)
            for _ in range(30):
                engine.tick(m, store, t, log=lambda *_: None, bars=bars)
                t += dt.timedelta(minutes=5)
        doc = json.loads(json.dumps(live.document(t), default=str))
        self.assertEqual(set(doc["charts"]), {"NIFTY", "BANKNIFTY", "SENSEX"})
        for c in doc["charts"].values():
            self.assertTrue(all(len(b) == 5 for b in c["bars"]))
            self.assertLess(c["day_start"], len(c["bars"]))
            self.assertTrue(all(0 <= e["i"] < len(c["bars"]) for e in c["events"]))
            self.assertEqual(len(c["ideas"]["list"]), len(BOOK["ideas"]))
        self.assertTrue({"risk:F&O", "exec:F&O", "chart"} <= set(doc["desks"]))
        self.assertTrue(any(f["who"] == "exec" and "BOUGHT" in f["text"] for f in doc["feed"]))
        self.assertLess(len(json.dumps(doc)), 80000)


class Push(unittest.TestCase):
    def test_replaces_one_file_keeps_the_other_and_grows_no_history(self):
        with tempfile.TemporaryDirectory() as d:
            origin, work = os.path.join(d, "o.git"), os.path.join(d, "w")
            subprocess.run(["git", "init", "-q", "--bare", origin], check=True)
            subprocess.run(["git", "clone", "-q", origin, work], check=True, capture_output=True)
            with open(os.path.join(work, "keep.txt"), "w") as f:
                f.write("mine")
            self.assertTrue(live.push(work, "session.json", {"n": 1}))
            self.assertTrue(live.push(work, "train.json", {"n": 2}))
            self.assertTrue(live.push(work, "session.json", {"n": 3}))
            self.assertEqual(git(origin, "rev-list", "--count", "live"), "1")
            self.assertEqual(json.loads(git(origin, "show", "live:session.json")), {"n": 3})
            self.assertEqual(json.loads(git(origin, "show", "live:train.json")), {"n": 2})
            self.assertIs(json.loads(git(origin, "show", "live:dashboard/vercel.json"))["git"]["deploymentEnabled"], False)
            self.assertEqual(git(work, "status", "--short"), "?? keep.txt")  # the working copy is untouched

    def test_failure_is_quiet(self):
        self.assertFalse(live.push("/nonexistent", "session.json", {}))


class Restart(unittest.TestCase):
    def test_only_a_waiting_run_counts(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("run", os.path.join(os.path.dirname(__file__), "..", "scripts", "run.py"))
        run = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(run)
        for status, want in (("queued", True), ("pending", True), ("in_progress", False), ("completed", False)):
            with mock.patch.object(run, "_gh", return_value={"workflow_runs": [{"status": status}]}):
                self.assertEqual(run._asked_to_restart("india"), want)
        with mock.patch.object(run, "_gh", side_effect=OSError("down")):
            self.assertFalse(run._asked_to_restart("india"))
        import datetime as dt
        ago = lambda m: (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for status, age, want in (("queued", 30, False), ("queued", 2, True), ("pending", 90, True)):   # a ghost run never starts
            with mock.patch.object(run, "_gh", return_value={"workflow_runs": [{"status": status, "created_at": ago(age)}]}):
                self.assertEqual(run._asked_to_restart("india"), want)


if __name__ == "__main__":
    unittest.main()
