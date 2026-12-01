"""#200: devloop.max_unmeasured_red_checks unmeasured red checks in a row stop a ticket as env."""

import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase  # noqa: E402


class T200Acceptance(LoopCase):
    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]
        clean = {k: v for k, v in os.environ.items() if not k.startswith("DEVLOOP_")}
        patch = mock.patch.dict(os.environ, clean, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def _marker(self, letters):
        with open(os.path.join(self.proj, ".red-unmeasured"), "w") as fh:
            fh.write(letters)

    # ------------------------------------------------------------ acceptance 4: end to end, default N
    def test_a4_two_unmeasured_red_checks_stop_as_env(self):
        self.config(max_rounds=3)
        self._marker("uuuuuu")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck", (t["state"], t.get("history")))
        self.assertEqual((t["stuck"]["reason"], t["round"]), ("env", 2), t.get("stuck"))
        text = t["stuck"]["text"]
        self.assertTrue(text.startswith("the red check ended unmeasured in each of the last 2 round(s) "
                                        "(devloop.max_unmeasured_red_checks)"), text)
        log_line = "red-check log: " + os.path.join(self.tmp, "wt", "runs", "1", "red-check", "run.log")
        self.assertIn(log_line, text)
        self.assertIn("last 15 lines of the red-check log:", text)
        self.assertIn("fake: the red check cannot run here", text)
        rows = [r for r in self.snap().inbox.values() if r.get("ref") == "1"]
        env = [r for r in rows if r.get("kind") == "env"]
        self.assertEqual(len(env), 1, [(r.get("kind"), r.get("ref")) for r in rows])
        self.assertIn(log_line, env[0].get("text") or "")
        self.assertEqual([r for r in rows if r.get("kind") == "decision"], [])
        fed = [h for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual([(h.get("round"), h.get("free")) for h in fed], [(1, "unmeasured")])
        with open(os.path.join(self.tmp, "plan", "count-verifier-1")) as fh:
            self.assertEqual(fh.read().strip(), "2")

    # ------------------------------------------------------------ acceptance 5: end to end, N = 1
    def test_a5_one_unmeasured_red_check_stops_with_n_1(self):
        self.config(max_rounds=3, max_unmeasured_red_checks=1)
        self._marker("u")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual(t["state"], "stuck", (t["state"], t.get("history")))
        self.assertEqual((t["stuck"]["reason"], t["round"]), ("env", 1), t.get("stuck"))
        self.assertTrue(t["stuck"]["text"].startswith(
            "the red check ended unmeasured in each of the last 1 round(s)"), t["stuck"]["text"])
        self.assertEqual([h for h in t["history"] if h["event"] == "feedback"], [])

    # ------------------------------------------------------------ acceptance 1: config
    def _config_module(self):
        if LOOP not in sys.path:
            sys.path.insert(0, LOOP)
        from core import config, osx
        return config, osx

    def test_a1_default_is_2_and_3_gives_3(self):
        config, _ = self._config_module()
        self.assertEqual(config.Config(self.proj).values.get("max_unmeasured_red_checks"), 2)
        self.config(max_unmeasured_red_checks=3)
        self.assertEqual(config.Config(self.proj).values.get("max_unmeasured_red_checks"), 3)

    def test_a1_bad_values_are_refused(self):
        config, osx = self._config_module()
        for v in (0, -1, True, "2", 1.5, None):
            with self.subTest(v=v):
                self.config(max_unmeasured_red_checks=v)
                with self.assertRaises(osx.OSFailure) as ctx:
                    config.Config(self.proj)
                self.assertIn("board/config.json devloop.max_unmeasured_red_checks must be a whole "
                              "number >= 1, not %r" % (v,), str(ctx.exception))


class UnmeasuredStreakUnits(unittest.TestCase):
    def test_counts_rounds_in_a_row_before_r(self):
        import ticket_issuer
        t = {"round": 4, "history": [
            {"event": "round start", "round": 1},
            {"event": "feedback", "round": 1, "free": "unmeasured"},
            {"event": "feedback", "round": 2},
            {"event": "feedback", "round": 3, "free": "unmeasured"}]}
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 4), 1)
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 3), 0)
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 2), 1)

    def test_newest_feedback_of_a_round_counts(self):
        import ticket_issuer
        t = {"round": 2, "history": [
            {"event": "round start", "round": 1},
            {"event": "feedback", "round": 1, "free": "unmeasured"},
            {"event": "feedback", "round": 1, "free": "merge"}]}
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 2), 0)

    def test_ignores_feedback_before_a_later_retry(self):
        import ticket_issuer
        t = {"round": 2, "history": [
            {"event": "round start", "round": 1},
            {"event": "feedback", "round": 1, "free": "unmeasured"},
            {"event": "feedback", "round": 2, "free": "unmeasured"},
            {"event": "round start", "round": 1},
            {"event": "feedback", "round": 1}]}
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 2), 0)
        self.assertEqual(ticket_issuer.unmeasured_streak(t, 3), 0)


class UnmeasuredEnvTextUnits(unittest.TestCase):
    def issuer(self, most, t):
        import ticket_issuer
        iss = object.__new__(ticket_issuer.Issuer)
        iss.id, iss._free = "9", None
        iss.cases_branch = "t/9-cases"
        iss.deadline = time.time() + 600
        iss.cfg = mock.Mock(worktree_root="/nowhere", max_unmeasured_red_checks=most)
        iss.cfg.runs_dir.return_value = "/nowhere/runs/9"
        iss.repo = mock.Mock()
        iss.test_slot = mock.Mock()
        iss.check_time = mock.Mock()
        iss.left = mock.Mock(return_value=600)
        iss.ticket = mock.Mock(return_value=t)
        return iss

    def stuck(self, log_dir, write=None):
        import ticket_issuer
        if write is not None:
            with open(os.path.join(log_dir, "run.log"), "w") as fh:
                fh.write(write)
        out = mock.Mock(status=ticket_issuer.testrun.UNMEASURED, detail="tests.run exited 2", log_dir=log_dir)
        iss = self.issuer(1, {"round": 1, "history": [{"event": "round start", "round": 1}]})
        with mock.patch.object(ticket_issuer.worktrees, "detached_tree"), \
                mock.patch.object(ticket_issuer.testrun, "run", return_value=out):
            with self.assertRaises(ticket_issuer.Stuck) as cm:
                iss.red_check(["x.y"])
        self.assertEqual(cm.exception.reason, "env")
        self.assertIsNone(iss._free)
        return cm.exception.text.split("\n")

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="red-check-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_missing_log(self):
        lines = self.stuck(self.dir)
        self.assertEqual(lines, [
            "the red check ended unmeasured in each of the last 1 round(s) (devloop.max_unmeasured_red_checks): "
            "the test interface could not run the verifier's cases on the code before the change "
            "(tests.run exited 2)",
            "red-check log: %s" % os.path.join(self.dir, "run.log"),
            "last 15 lines of the red-check log:",
            "(the log is missing or empty)"])

    def test_empty_log(self):
        self.assertEqual(self.stuck(self.dir, "")[-1], "(the log is missing or empty)")

    def test_last_15_lines(self):
        lines = self.stuck(self.dir, "".join("line %d\n" % i for i in range(30)))
        self.assertEqual(lines[3:], ["line %d" % i for i in range(15, 30)])


class UnmeasuredEnvLoop(LoopCase):
    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]

    def marker(self, letters):
        with open(os.path.join(self.proj, ".red-unmeasured"), "w") as fh:
            fh.write(letters)

    def test_a_broken_streak_lands(self):
        self.config(max_rounds=2)
        self.marker("umum")
        self.plan(verifier={"1": ["ok", "weak", "ok"]})
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 4), (t.get("stuck"), t.get("feedback")))
        frees = [h.get("free") for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual(frees, ["unmeasured", "red_check", "unmeasured"])
        self.assertNotIn("env", self.inbox_kinds())

    def test_three_allowed_two_in_a_row_lands(self):
        self.config(max_unmeasured_red_checks=3)
        self.marker("uu")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 3), (t.get("stuck"), t.get("feedback")))
        self.assertNotIn("env", self.inbox_kinds())


if __name__ == "__main__":
    unittest.main()
