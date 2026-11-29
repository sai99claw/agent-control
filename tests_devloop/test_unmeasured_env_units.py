"""#200: unmeasured red checks in a row stop a ticket as env (implementer's unit tests)."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402  (puts devloop on sys.path)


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

    def test_below_the_count_is_a_free_round(self):
        import ticket_issuer
        out = mock.Mock(status=ticket_issuer.testrun.UNMEASURED, detail="tests.run exited 2", log_dir=self.dir)
        iss = self.issuer(3, {"round": 3, "history": [
            {"event": "round start", "round": 1},
            {"event": "feedback", "round": 1, "free": "unmeasured"},
            {"event": "feedback", "round": 2, "free": "unmeasured"}]})
        with mock.patch.object(ticket_issuer.worktrees, "detached_tree"), \
                mock.patch.object(ticket_issuer.testrun, "run", return_value=out):
            with self.assertRaises(ticket_issuer.Stuck):
                iss.red_check(["x.y"])
        iss = self.issuer(3, {"round": 2, "history": [
            {"event": "round start", "round": 1},
            {"event": "feedback", "round": 1, "free": "unmeasured"}]})
        with mock.patch.object(ticket_issuer.worktrees, "detached_tree"), \
                mock.patch.object(ticket_issuer.testrun, "run", return_value=out):
            self.assertIn("could not be run", iss.red_check(["x.y"]))
        self.assertEqual(iss._free, "unmeasured")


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
