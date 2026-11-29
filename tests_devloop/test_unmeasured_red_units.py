"""Issuer.red_check on an unmeasured run (implementer's unit tests of #199)."""
import os
import time
import unittest
from unittest import mock

from loop_harness import HERE  # noqa: F401  (puts devloop on sys.path)


class UnmeasuredRedUnits(unittest.TestCase):
    def issuer(self, free):
        import ticket_issuer
        iss = object.__new__(ticket_issuer.Issuer)
        iss.id, iss._free = "9", free
        iss.cases_branch = "t/9-cases"
        iss.deadline = time.time() + 600
        iss.cfg = mock.Mock(worktree_root="/nowhere", max_unmeasured_red_checks=2)
        iss.ticket = mock.Mock(return_value={"round": 1, "history": []})   # #200: no unmeasured round before
        iss.cfg.runs_dir.return_value = "/nowhere/runs/9"
        iss.repo = mock.Mock()
        iss.test_slot = mock.Mock()
        iss.check_time = mock.Mock()
        iss.left = mock.Mock(return_value=600)
        return iss

    def test_unmeasured_replaces_an_earlier_free_reason_of_the_round(self):
        import ticket_issuer
        out = mock.Mock(status=ticket_issuer.testrun.UNMEASURED, detail="tests.run exited 2")
        for earlier in (None, "agent_env", "revision", "merge"):
            with self.subTest(earlier=earlier):
                iss = self.issuer(earlier)
                with mock.patch.object(ticket_issuer.worktrees, "detached_tree"), \
                        mock.patch.object(ticket_issuer.testrun, "run", return_value=out):
                    text = iss.red_check(["x.y"])
                self.assertEqual(iss._free, "unmeasured")
                self.assertEqual(text, "the cases could not be run on the code before the change "
                                       "(tests.run exited 2)")


if __name__ == "__main__":
    unittest.main()
