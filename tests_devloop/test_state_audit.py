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


class F2StoppedAfterIntegrate(LoopCase):
    """An issuer that moved int/g1 to t/1 and was stopped before its 'merged' write: the code is in
    the target, so the ticket is merged, not ready (SIGTERM: release(); SIGKILL: the controller)."""

    def setup_running(self, integrate=True):
        self.add(1)
        git(self.proj, "branch", "int/g1", "main")
        base = git(self.proj, "rev-parse", "int/g1")
        git(self.proj, "checkout", "-q", "-b", "t/1", "int/g1")
        if integrate:
            with open(os.path.join(self.proj, "one.txt"), "w") as fh:
                fh.write("one\n")
            git(self.proj, "add", "one.txt")
            git(self.proj, "commit", "-q", "-m", "ticket 1")
        git(self.proj, "checkout", "-q", "main")
        if integrate:
            git(self.proj, "update-ref", "refs/heads/int/g1", git(self.proj, "rev-parse", "t/1"), base)
        t = dict(self.snap().ticket("1"), state="running", group="g1", target="int/g1", round=1,
                 claimed_at=osx.now(), branch_base={"t/1": base})
        put(self.pool, t, {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1"],
                           "fix_round": 0, "job": None})

    def issuer_interrupted(self):
        import signal
        import ticket_issuer
        from core.config import Config
        for sig in (signal.SIGTERM, signal.SIGINT):     # _outcome ignores them after Interrupted (D-120)
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))
        issuer = ticket_issuer.Issuer(Config(self.proj), self.pool, "1", "int/g1")

        def go():
            issuer.claim()
            raise ticket_issuer.Interrupted("signal 15")
        issuer.go = go
        with contextlib.redirect_stderr(io.StringIO()):
            return ticket_issuer._go(issuer)

    def controller(self):
        import ticket_controller
        from core.config import Config
        return ticket_controller.Controller(Config(self.proj), self.pool)

    def check_merged(self):
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t.get("run")), ("merged", None), t.get("history"))
        ev = t["history"][-1]
        self.assertEqual((ev.get("event"), ev.get("target")), ("merged", "int/g1"), ev)

    def test_sigterm_after_the_target_moved_records_merged(self):
        self.setup_running()
        self.assertEqual(self.issuer_interrupted(), 4)
        self.check_merged()

    def test_sigterm_before_any_commit_still_goes_back_to_ready(self):
        self.setup_running(integrate=False)
        self.assertEqual(self.issuer_interrupted(), 4)
        self.assertEqual(self.state(1), "ready")

    def test_dead_issuer_after_the_target_moved_records_merged(self):
        self.setup_running()
        self.controller()._release_orphan("1")
        self.check_merged()

    def test_dead_issuer_with_its_code_not_in_the_target_goes_back_to_ready(self):
        self.setup_running()
        git(self.proj, "update-ref", "refs/heads/int/g1", self.snap().ticket("1")["branch_base"]["t/1"])
        self.controller()._release_orphan("1")
        self.assertEqual(self.state(1), "ready")


class F6ClaimAfterMove(LoopCase):
    """dispatch reads a snapshot, then claims: an `actl dag move` in between must not leave the
    ticket running in its old group while its new group lists it too."""

    def test_a_move_between_snapshot_and_claim_is_not_claimed(self):
        import ticket_controller
        from controller import dispatch
        from core.config import Config
        self.add(1)
        self.add(2)          # g1 keeps a member after the move, so it stays open
        put(self.pool, dict(self.snap().ticket("2"), group="g1", state="merged", target="int/g1"))
        put(self.pool, dict(self.snap().ticket("1"), group="g1"),
            {"id": "g1", "branch": "int/g1", "state": "open", "members": ["1", "2"], "fix_round": 0, "job": None})
        put(self.pool, None, {"id": "g2", "branch": "int/g2", "state": "open", "members": [], "fix_round": 0,
                              "job": None}, why="g2")
        before = self.snap()                       # what dispatch decided on
        res = self.run_py("dag_edit.py", "move", "1", "--to", "g2", "--reason", "race")
        self.assertEqual(res.returncode, 0, res.stderr)
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        spawned = []
        with mock.patch.object(dispatch.osx, "spawn", lambda argv, **kw: spawned.append(argv) or mock.Mock()):
            c.dispatch(before)
        t = self.snap().ticket("1")
        groups = self.snap().groups
        holders = sorted(gid for gid, g in groups.items() if "1" in (g.get("members") or []))
        self.assertEqual(holders, ["g2"], groups)
        self.assertEqual((t["state"], t["group"]), ("ready", "g2"))
        self.assertEqual(spawned, [])


if __name__ == "__main__":
    unittest.main()
