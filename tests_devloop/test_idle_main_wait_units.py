"""ready_waits and the main_wait keyword of idle_lines, on stand-in snapshots (no git)"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP  # noqa: E402,F401
from core.pool import Snapshot  # noqa: E402
import ticket_controller  # noqa: E402


class ReadyWaitsUnits(unittest.TestCase):
    def snap(self, dep_state="landed"):
        return Snapshot({
            "dag": {"tickets": {"1": {"depends_on": []}, "2": {"depends_on": ["1", "9"]}}},
            "tickets": {"1": {"id": "1", "state": dep_state, "group": "g1"},
                        "2": {"id": "2", "state": "ready", "group": "g2"}},
            "groups": {"g1": {"id": "g1", "state": "open", "members": ["1"]},
                       "g2": {"id": "g2", "state": "open", "members": ["2"]}}, "inbox": {}})

    def test_main_text_follows_dependency_texts(self):
        snap = self.snap()
        got = ticket_controller.ready_waits(snap, "2", snap.groups["g2"], lambda g: "X " + g["id"])
        self.assertEqual(got, ["#9 missing", "X g2"])

    def test_no_main_text_without_landed_dependency_or_arguments(self):
        snap = self.snap("ready")
        self.assertEqual(ticket_controller.ready_waits(snap, "2", snap.groups["g2"], lambda g: "X"),
                         ["#1 ready", "#9 missing"])
        snap = self.snap()
        self.assertEqual(ticket_controller.ready_waits(snap, "2"), ["#9 missing"])
        self.assertEqual(ticket_controller.ready_waits(snap, "2", snap.groups["g2"], lambda g: None), ["#9 missing"])

    def test_idle_lines_keyword(self):
        snap = self.snap()
        lines = ticket_controller.idle_lines(snap, main_wait=lambda g: "X")
        self.assertIn("#2 ready, waits for: #9 missing, X", lines)
        self.assertIn("#2 ready, waits for: #9 missing", ticket_controller.idle_lines(snap))


if __name__ == "__main__":
    unittest.main()
