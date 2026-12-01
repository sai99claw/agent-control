"""#199: a red check that ends unmeasured is a free round and keeps its text in the feedback."""

import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402


class T199Acceptance(LoopCase):
    def setUp(self):
        super().setUp()
        for name in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[name]

    # ------------------------------------------------------------ acceptance 4: end to end
    def test_a4_unmeasured_red_check_is_a_free_round_end_to_end(self):
        self.config(max_rounds=1)
        with open(os.path.join(self.proj, ".red-unmeasured"), "w") as fh:
            fh.write("u")
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        t = self.snap().ticket("1")
        self.assertEqual((t["state"], t["round"]), ("landed", 2),
                         "feedback: %s" % (t.get("feedback") or [])[-1:])
        fed = [h for h in t["history"] if h["event"] == "feedback"]
        self.assertEqual(len(fed), 1, fed)
        self.assertEqual((fed[0].get("round"), fed[0].get("free")), (1, "unmeasured"))
        roles = [(c["role"], c["round"]) for c in t["cost"]]
        self.assertEqual(roles, [("worker", 1), ("verifier", 1), ("verifier", 2)])
        log = git(self.pool_path, "log", "--format=%H", "--grep", "#1: round 1 feedback")
        self.assertTrue(log.strip(), "no round 1 feedback commit in the pool")
        old = json.loads(git(self.pool_path, "show", "%s:tickets/1.json" % log.split()[0]))
        text = old["feedback"][-1]
        self.assertIn("could not be run on the code before the change", text)
        self.assertIn("tests.run exited 2", text)

    # ------------------------------------------------------------ acceptances 2 and 3: units
    FIXTURE = {"round": 3, "feedback": ["round 3: last"],
               "history": [{"event": "round start", "round": 1},
                           {"event": "feedback", "round": 1, "free": "unmeasured"},
                           {"event": "feedback", "round": 2, "free": "agent_env"},
                           {"event": "feedback", "round": 3}]}

    def _issuer_module(self):
        if LOOP not in sys.path:
            sys.path.insert(0, LOOP)
        import ticket_issuer
        self.assertTrue(hasattr(ticket_issuer, "free_rounds"), "ticket_issuer.free_rounds is missing")
        self.assertTrue(hasattr(ticket_issuer, "rounds_text"), "ticket_issuer.rounds_text is missing")
        return ticket_issuer

    def test_a3_free_rounds_counts_unmeasured(self):
        ti = self._issuer_module()
        self.assertEqual(ti.free_rounds(json.loads(json.dumps(self.FIXTURE))),
                         {"merge": 0, "revision": 0, "agent_env": 1, "unmeasured": 1, "red_check": 0})

    def test_a3_rounds_text_names_unmeasured_red_check(self):
        ti = self._issuer_module()
        self.assertEqual(ti.rounds_text(json.loads(json.dumps(self.FIXTURE))),
                         "3 rounds used and still not passing (1 real red, 2 free: 0 merge conflict, "
                         "0 revision, 1 agent environment, 1 unmeasured red check); last feedback:\n"
                         "round 3: last")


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
