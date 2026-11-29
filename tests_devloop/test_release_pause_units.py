"""release pause: core/release_pause.py helpers, release_switch.py's arguments, the controller's hold"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import osx, release_pause  # noqa: E402
from core.pool import Snapshot  # noqa: E402


class PageLines(unittest.TestCase):
    def test_null_by_and_reason_show_a_dash(self):
        lines = release_pause.page_lines({"id": 3, "at": "2026-11-28T10:00:00Z", "by": None, "reason": None}, "g4")
        self.assertEqual(lines[0], "paused 2026-11-28T10:00:00Z (pause 3); by: -; reason: -")
        self.assertTrue(lines[1].endswith("`actl tickets release g4` releases one group now"), lines[1])

    def test_given_by_and_reason(self):
        lines = release_pause.page_lines({"id": 1, "at": "A", "by": "me", "reason": "wait"}, "g1")
        self.assertEqual(lines[0], "paused A (pause 1); by: me; reason: wait")

    def test_paused_of_odd_records(self):
        for rel in (None, {}, {"paused": None}, {"paused": "yes"}, []):
            self.assertIsNone(release_pause.paused(Snapshot({"release": rel})), rel)
        self.assertIsNone(release_pause.paused(object()))
        self.assertEqual(release_pause.paused(Snapshot({"release": {"paused": {"id": 2}}})), {"id": 2})


class Switch(LoopCase):
    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]

    def rel(self):
        with open(os.path.join(self.pool_path, "release.json")) as fh:
            return json.load(fh)

    def test_blank_by_is_null_and_the_ids_count_on_after_a_cleared_pause(self):
        res = self.run_py("release_switch.py", "pause", "--by", "  ", "--reason", "x", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.rel()["paused"]["by"], self.rel()["paused"]["reason"]), (None, "x"))
        rec = dict(self.rel(), paused=None)       # what a later resume leaves (not this ticket's command)
        self.pool.update(lambda tx: tx.write("release.json", rec), "test: resumed")
        res = self.run_py("release_switch.py", "pause", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.rel()["paused"]["id"], self.rel()["pauses"]), (2, 2))
        self.assertEqual([r["id"] for r in self.rel()["history"]], [1, 2])

    def test_already_paused_raises_inside_the_write(self):
        self.pool.update(lambda tx: release_pause.pause(tx, None, None), "test")
        head = git(self.pool_path, "rev-parse", "HEAD")
        with self.assertRaises(osx.OSFailure) as ctx:
            self.pool.update(lambda tx: release_pause.pause(tx, "x", "y"), "test")
        self.assertIn("releases are already paused (pause 1 since ", str(ctx.exception))
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), head)


class Hold(LoopCase):
    """land() and after_release() while paused: held, one page per pause."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]
        self.sha = git(self.proj, "rev-parse", "main").strip()

    def test_hold_is_first_only_for_the_first_group_of_a_pause(self):
        def groups(tx):
            for gid in ("g1", "g2"):
                tx.put_group({"id": gid, "state": "landed", "members": []})
        self.pool.update(groups, "test")
        self.pool.update(lambda tx: release_pause.pause(tx, None, None), "test")

        def hold(gid):
            def change(tx):
                g, mark = tx.data.groups[gid], release_pause.paused(tx.data)
                first = release_pause.hold(tx, g, mark)
                tx.put_group(g)
                return first
            return self.pool.update(change, "test")
        self.assertTrue(hold("g1"))
        self.assertFalse(hold("g2"))
        g2 = self.snap().groups["g2"]
        self.assertEqual((g2["release"], g2["release_held"]["pause"]), ("held", 1))

    def test_rc1_not_paused_still_runs_once_more(self):
        import ticket_controller
        from unittest import mock
        from core.config import Config
        self.add(1, state="landed", group="g1", landed_sha=self.sha)
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "landed", "landed_sha": self.sha, "branch": "int/g1", "members": ["1"],
            "release": "pending", "release_log": "x.log", "job": None, "fix_round": 0}), "test")
        out = os.path.join(self.tmp, "out.json")
        with open(out, "w") as fh:
            json.dump({"ok": False, "text": "rc 1\nx"}, fh)
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        with mock.patch.object(c, "release_fix", return_value={"fix_tickets": [], "fix_open": ["9"], "line": "l"}), \
                mock.patch.object(c, "start_release") as start:
            c.after_release("g1", {"kind": "release", "out": out}, 1)
        start.assert_called_once_with("g1", self.sha, ["1"], rerun={"fix_tickets": [], "fix_open": ["9"], "line": "l"})
        self.assertNotIn("release_held", self.snap().groups["g1"])


if __name__ == "__main__":
    unittest.main()
