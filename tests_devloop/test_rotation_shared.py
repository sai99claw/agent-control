"""#225: the turn counter of a rotating tier lives in the machine folder and is keyed by the tier's
members, so projects and roles continue each other's turn. Expected keys are written from the members'
basenames (the ticket's acceptance items 1-4), not computed with core.cooldown.key."""

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402

X = ["--model", "x"]     # D-113: every configured command names its model
from core.pool import Pool  # noqa: E402


class T225Acceptance(LoopCase):
    """P1 = the harness project, P2 made here; both share KEEPDAG_MACHINE_DIR = <tmp>/machine."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.machine = os.path.join(self.tmp, "machine")
        self.env["KEEPDAG_MACHINE_DIR"] = os.environ["KEEPDAG_MACHINE_DIR"] = self.machine
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.p1 = self.proj
        self.p2 = os.path.join(self.tmp, "proj2")
        os.makedirs(os.path.join(self.p2, "board"))
        with open(os.path.join(self.p1, "board", "config.json")) as fh:
            cfg = json.load(fh)
        cfg["devloop"]["pool"] = os.path.join(self.tmp, "pool2")
        cfg["devloop"]["worktrees"] = os.path.join(self.tmp, "wt2")
        with open(os.path.join(self.p2, "board", "config.json"), "w") as fh:
            json.dump(cfg, fh)
        with open(os.path.join(self.p2, "README.md"), "w") as fh:
            fh.write("two\n")
        git(self.p2, "init", "-q", "-b", "main")
        git(self.p2, "config", "user.name", "t")
        git(self.p2, "config", "user.email", "t@t")
        git(self.p2, "add", "-A")
        git(self.p2, "commit", "-q", "-m", "init")
        self.pool2 = Pool(os.path.join(self.tmp, "pool2"), remote=None).init()
        self.rot = os.path.join(self.machine, "rotation.json")
        self.old1 = os.path.join(self.tmp, "wt", "rotation.json")
        self.old2 = os.path.join(self.tmp, "wt2", "rotation.json")

    # ------------------------------------------------------------ helpers

    def _script(self, name):
        d = os.path.join(self.tmp, "bin")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(path, 0o755)
        return path

    def _agents(self, proj, **roles):
        path = os.path.join(proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["devloop"]["agents"].update(roles)
        with open(path, "w") as fh:
            json.dump(cfg, fh)

    def _order(self, proj, role):
        from core.config import Config
        from core import agents
        return agents.chain_order(Config(proj), role, None)

    def _first(self, proj, role):
        order = self._order(proj, role)
        self.assertTrue(order, "empty chain")
        return order[0][1][0]

    def _tiers(self):
        self.assertTrue(os.path.exists(self.rot), "no rotation.json in the machine folder")
        with open(self.rot) as fh:
            data = json.load(fh)
        self.assertEqual(data.get("version"), 1)
        self.assertIsInstance(data.get("tiers"), dict)
        return data["tiers"]

    # ------------------------------------------------------------ item 1

    def test_item1_path_is_the_machine_folder_and_the_worktrees_file_is_not_used(self):
        from core.config import Config
        from core import rotation
        cfg = Config(self.p1)
        self.assertEqual(rotation.path(cfg), self.rot)
        m1, m2 = self._script("m1"), self._script("m2")
        self._agents(self.p1, worker=[{"rotate": [[m1] + X, [m2] + X]}])
        # an old per-project record under the member key: it must not be read
        os.makedirs(os.path.dirname(self.old1), exist_ok=True)
        stale = {"version": 1, "tiers": {'["m1 x", "m2 x"]': {"last": 0}, "worker/0": {"last": 0}}}
        with open(self.old1, "w") as fh:
            json.dump(stale, fh)
        self.assertEqual(self._first(self.p1, "worker"), m1)
        self.assertTrue(os.path.exists(self.rot + ".lock"), "no rotation.json.lock beside the file")
        self.assertEqual(self._tiers(), {'["m1 x", "m2 x"]': {"last": 0}})
        with open(self.old1) as fh:
            self.assertEqual(json.load(fh), stale, "<worktrees>/rotation.json was rewritten")
        self.assertFalse(os.path.exists(self.old2))

    # ------------------------------------------------------------ item 2

    def test_item2_key_is_the_members_cooldown_keys_in_configured_order(self):
        a, b = self._script("m1.sh"), self._script("m2.sh")
        self._agents(self.p1, worker=[[self._script("solo")] + X, {"rotate": [[a] + X, [b, "--model", "opus"]]}])
        order = self._order(self.p1, "worker")
        self.assertEqual([argv[0] for _, argv in order][1], a)
        self.assertEqual(self._tiers(), {'["m1.sh x", "m2.sh opus"]': {"last": 0}})
        order = self._order(self.p1, "worker")
        self.assertEqual(order[1][1], [b, "--model", "opus"])
        self.assertEqual(self._tiers(), {'["m1.sh x", "m2.sh opus"]': {"last": 1}})

    # ------------------------------------------------------------ item 3

    def test_item3_two_projects_continue_one_turn(self):
        m1, m2 = self._script("m1"), self._script("m2")
        for proj in (self.p1, self.p2):
            self._agents(proj, worker=[{"rotate": [[m1] + X, [m2] + X]}])
        self.assertEqual(self._first(self.p1, "worker"), m1)
        self.assertEqual(self._first(self.p2, "worker"), m2, "P2 did not continue P1's turn")
        self.assertEqual(self._first(self.p1, "worker"), m1)
        self.assertEqual(self._tiers(), {'["m1 x", "m2 x"]': {"last": 0}})
        self.assertFalse(os.path.exists(self.old1), "P1 wrote <worktrees>/rotation.json")
        self.assertFalse(os.path.exists(self.old2), "P2 wrote <worktrees>/rotation.json")

    # ------------------------------------------------------------ item 4

    def test_item4_roles_share_a_tier_of_the_same_members(self):
        m1, m2 = self._script("m1"), self._script("m2")
        self._agents(self.p1, worker=[{"rotate": [[m1] + X, [m2] + X]}], verifier=[{"rotate": [[m1] + X, [m2] + X]}])
        self.assertEqual(self._first(self.p1, "worker"), m1)
        self.assertEqual(self._first(self.p1, "verifier"), m2, "verifier did not continue worker's turn")
        self.assertEqual(self._tiers(), {'["m1 x", "m2 x"]': {"last": 1}})

    def test_item4_other_members_order_or_model_count_apart(self):
        m1, m2, m3 = self._script("m1"), self._script("m2"), self._script("m3")
        self._agents(self.p1, verifier=[{"rotate": [[m1] + X, [m2] + X]}])
        self.assertEqual(self._first(self.p1, "verifier"), m1)
        shared = {'["m1 x", "m2 x"]': {"last": 0}}
        self.assertEqual(self._tiers(), shared)
        variants = [
            ("other members", [[m1] + X, [m3] + X], '["m1 x", "m3 x"]'),
            ("other order", [[m2] + X, [m1] + X], '["m2 x", "m1 x"]'),
            ("other model", [[m1, "--model", "opus"], [m2] + X], '["m1 opus", "m2 x"]'),
        ]
        for label, members, key in variants:
            with self.subTest(variant=label):
                # the same role, so a per-role counter would step past member 0 here
                self._agents(self.p1, worker=[{"rotate": members}])
                self._order(self.p1, "worker")
                order = self._order(self.p1, "worker")
                self.assertEqual(order[0][1], members[1], "second start of its own tier")
                tiers = self._tiers()
                self.assertEqual(tiers.get(key), {"last": 1})
                self.assertEqual(tiers.get('["m1 x", "m2 x"]'), {"last": 0}, "the shared tier moved")


if __name__ == "__main__":
    unittest.main()
