"""release resume: release_switch.newest_of / resume_lines, core/release_pause.resume's event"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402
from core import osx, release_pause  # noqa: E402
from core.gitx import Git  # noqa: E402

sys.path.insert(0, LOOP)
import release_switch  # noqa: E402


class Newest(LoopCase):
    def setUp(self):
        super().setUp()
        self.c1 = git(self.proj, "rev-parse", "main").strip()
        git(self.proj, "commit", "-q", "--allow-empty", "-m", "later")
        self.c2 = git(self.proj, "rev-parse", "main").strip()
        self.git = Git(self.proj)

    def test_ancestry_decides_not_order(self):
        self.assertEqual(release_switch.newest_of(["g2", "g1"], {"g1": self.c1, "g2": self.c2}, self.git), "g2")
        self.assertEqual(release_switch.newest_of(["g1", "g2"], {"g1": self.c2, "g2": self.c1}, self.git), "g1")

    def test_an_unresolvable_sha_is_older_than_every_other(self):
        bad = "0" * 40
        for order in (["g1", "g2"], ["g2", "g1"]):
            self.assertEqual(release_switch.newest_of(order, {"g1": bad, "g2": self.c1}, self.git), "g2")
            self.assertEqual(release_switch.newest_of(order, {"g1": None, "g2": self.c1}, self.git), "g2")
        self.assertEqual(release_switch.newest_of(["g3", "g1", "g2"], {"g1": self.c1, "g2": self.c2, "g3": bad},
                                                  self.git), "g2")


class Lines(unittest.TestCase):
    groups = {"g2": {"landed_sha": "abcdef0123456789", "release": "held"},
              "g3": {"landed_sha": "fedcba9876543210", "release": "failed"}}

    def test_held_newest_and_superseded(self):
        self.assertEqual(release_switch.resume_lines(
            {"id": 4, "newest": "g2", "release": "g2", "superseded": ["g1", "g0"]}, self.groups),
            ["releases resumed (pause 4 ended)",
             "release of g2 (abcdef012345) starts at the controller's next tick "
             "(start one with `actl run` when none runs)",
             "superseded: g1, g0"])

    def test_released_on_purpose(self):
        self.assertEqual(release_switch.resume_lines(
            {"id": 1, "newest": "g3", "release": None, "superseded": []}, self.groups),
            ["releases resumed (pause 1 ended)",
             "nothing to release: g3 (fedcba987654), the newest group landed during the pause, "
             "had its release run on purpose (failed)"])

    def test_nothing_held(self):
        self.assertEqual(release_switch.resume_lines(
            {"id": 2, "newest": None, "release": None, "superseded": []}, {}),
            ["releases resumed (pause 2 ended)", "nothing was held"])


class Resume(LoopCase):
    def rel(self):
        with open(os.path.join(self.pool_path, "release.json")) as fh:
            return json.load(fh)

    def test_event_and_superseded_groups(self):
        self.pool.update(lambda tx: release_pause.pause(tx, None, None), "test")

        def groups(tx):
            tx.put_group({"id": "g1", "state": "landed", "members": [], "release": "held",
                          "release_held": {"pause": 1, "at": "A"}, "created": "2026-11-28T09:00:00Z"})
            tx.put_group({"id": "g2", "state": "landed", "members": [], "release": "held",
                          "release_held": {"pause": 1, "at": "B"}, "created": "2026-11-28T09:30:00Z"})
            tx.put_group({"id": "g3", "state": "landed", "members": [], "release": "ok",
                          "created": "2026-11-28T08:00:00Z"})
        self.pool.update(groups, "test")
        seen = []

        def newest(cands):
            seen.append(sorted(cands))
            return "g2"
        res = self.pool.update(lambda tx: release_pause.resume(tx, " me ", newest), "test")
        self.assertEqual(seen, [["g1", "g2"]])
        self.assertEqual(res, {"id": 1, "newest": "g2", "release": "g2", "superseded": ["g1"]})
        last = dict(self.rel()["history"][-1])
        last.pop("at")
        self.assertEqual(last, {"event": "resumed", "id": 1, "by": "me", "release": "g2", "superseded": ["g1"]})
        self.assertIsNone(self.rel()["paused"])
        g1 = self.snap().groups["g1"]
        self.assertEqual((g1["release"], g1["release_superseded"]["by"]), ("superseded", "g2"))
        self.assertEqual((g1["history"][-1]["event"], g1["history"][-1]["by"]), ("release superseded", "g2"))
        self.assertEqual(self.snap().groups["g2"]["release"], "held")
        with self.assertRaises(osx.OSFailure):
            self.pool.update(lambda tx: release_pause.resume(tx, None, newest), "test")


if __name__ == "__main__":
    unittest.main()
