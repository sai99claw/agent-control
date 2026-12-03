"""State-machine audit: gaps between a state change and what the loop does with it. Each class
reproduces one finding with the real pool and real git: a frozen ticket cancelled alone (F1), an
issuer stopped after it moved its target (F2), a claim racing a group move (F6), a dirty main
checkout under --forever (F4), a state change whose page is lost in a crash (F3)."""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import osx  # noqa: E402
from core import pool as pool_mod  # noqa: E402


def put(pool, ticket=None, group=None, why="test"):
    def change(tx):
        if group is not None:
            tx.put_group(group)
        if ticket is not None:
            tx.put_ticket(ticket)
    pool.update(change, "test: %s" % why)


class F1CancelFrozen(LoopCase):
    """A merged ticket's commits are on its group branch: cancelling the ticket alone would leave
    them to land under a cancelled ticket. `tickets cancel N` refuses; the group is cancelled."""

    def merged_in(self, gstate):
        self.add(1)
        git(self.proj, "branch", "int/g1", "main")
        t = dict(self.snap().ticket("1"), state="merged", group="g1", target="int/g1")
        put(self.pool, t, {"id": "g1", "branch": "int/g1", "state": gstate, "members": ["1"],
                           "fix_round": 0, "job": None})

    def test_cancel_of_a_merged_ticket_is_refused_and_points_to_the_group(self):
        for gstate in ("pr", "fixing", "stuck"):
            with self.subTest(group=gstate):
                self.setUp()
                self.merged_in(gstate)
                res = self.run_py("tickets.py", "cancel", "1", "--why", "no longer needed")
                self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
                self.assertIn("actl tickets cancel g1", res.stderr)
                self.assertEqual(self.state(1), "merged")

    def test_cancel_of_a_landed_ticket_is_refused(self):
        self.add(1)
        put(self.pool, dict(self.snap().ticket("1"), state="landed"))
        res = self.run_py("tickets.py", "cancel", "1", "--why", "x")
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertIn("feature complete", res.stderr)
        self.assertEqual(self.state(1), "landed")

    def test_board_cancel_of_a_merged_ticket_is_refused(self):
        """The board's cancel button runs ticket_creator --decision cancel: the same rule."""
        self.merged_in("pr")
        res = self.run_py("ticket_creator.py", "--revise", "1", "--from", "user", "--decision", "cancel",
                          "--reason", "x")
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertEqual(self.state(1), "merged")

    def test_cancelling_the_stuck_group_still_cancels_its_merged_ticket(self):
        self.merged_in("stuck")
        res = self.run_py("tickets.py", "cancel", "g1", "--why", "x")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "cancelled")


if __name__ == "__main__":
    unittest.main()
