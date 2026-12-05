"""#223: a pool records the realpath of the project root that uses it, and devloop refuses it from another root"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HOME, LOOP, GitIsolatedCase, git  # noqa: E402,F401
from core.pool import Pool  # noqa: E402


class T223Acceptance(GitIsolatedCase):
    """Two projects one/two at <tmp>/x/app and <tmp>/y/app (same basename) configured with one pool."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="t223-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pool = os.path.join(self.tmp, "pool")
        self.r1 = self._project("x", "wt-x", self.pool)
        self.r2 = self._project("y", "wt-y", self.pool)

    def _project(self, parent, wt, pool):
        root = os.path.join(self.tmp, parent, "app")
        os.makedirs(os.path.join(root, "board"))
        git(root, "init", "-q", "-b", "main")
        self._configure(root, wt, pool)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        return root

    def _configure(self, root, wt, pool):
        cfg = {"config_version": 2, "devloop": {
            "release": "true", "pool": pool, "worktrees": os.path.join(self.tmp, wt),
            "remote": None, "pool_remote": None}}
        with open(os.path.join(root, "board", "config.json"), "w") as fh:
            json.dump(cfg, fh)

    def _env(self, root):
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEVLOOP_")}
        env["KEEPDAG_COOLDOWN_FILE"] = os.path.join(self.tmp, "cooldown.json")
        env["KEEPDAG_ACCOUNTS_DIR"] = os.path.join(self.tmp, "accounts")
        env["KEEPDAG_ROOT"] = root
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _run(self, script, root, *args):
        return subprocess.run(["python3", os.path.join(LOOP, script)] + list(args), cwd=self.tmp,
                              env=self._env(root), capture_output=True, text=True, timeout=120)

    def _record(self, pool):
        return os.path.join(pool, ".git", "devloop-root")

    def _read(self, path):
        with open(path) as fh:
            return fh.read()

    def _refusal(self, pool, recorded, other):
        p = os.path.abspath(pool)
        f = os.path.join(p, ".git", "devloop-root")
        b = os.path.realpath(other)
        return ("the pool %s is recorded for the project at %s (%s), not for %s: two projects must not share "
                "a pool; set devloop.pool in %s/board/config.json to a pool of its own, or remove %s if %s is "
                "that project moved" % (p, os.path.realpath(recorded), f, b, b, f, b))

    def _init_r1(self):
        res = self._run("tickets.py", self.r1, "init")
        self.assertEqual(res.returncode, 0, "init with KEEPDAG_ROOT=R1 failed: %s" % res.stderr[-2000:])
        return res

    # item 2
    def test_init_writes_record(self):
        self._init_r1()
        rec = self._record(self.pool)
        self.assertTrue(os.path.isfile(rec), "init wrote no <pool>/.git/devloop-root")
        self.assertEqual(self._read(rec), os.path.realpath(self.r1) + "\n")

    # item 3
    def test_list_from_other_root_refused(self):
        self._init_r1()
        rec = self._record(self.pool)
        before = self._read(rec) if os.path.isfile(rec) else None
        head = git(self.pool, "rev-parse", "HEAD")
        res = self._run("tickets.py", self.r2, "list")
        self.assertEqual(res.returncode, 2, "list from R2 exit %s, stderr %r" % (res.returncode, res.stderr[-500:]))
        self.assertEqual(res.stdout, "")
        self.assertEqual(res.stderr.splitlines(), ["tickets: " + self._refusal(self.pool, self.r1, self.r2)])
        self.assertTrue(os.path.isfile(rec))
        self.assertEqual(self._read(rec), before)
        self.assertEqual(git(self.pool, "rev-parse", "HEAD"), head)

    # item 4
    def test_controller_from_other_root_refused(self):
        self._init_r1()
        head = git(self.pool, "rev-parse", "HEAD")
        inbox = sorted(os.listdir(os.path.join(self.pool, "inbox")))
        res = self._run("ticket_controller.py", self.r2)
        self.assertEqual(res.returncode, 2, "controller from R2 exit %s, stderr %r"
                         % (res.returncode, res.stderr[-500:]))
        line = "ticket_controller: " + self._refusal(self.pool, self.r1, self.r2)
        self.assertIn(line, res.stderr.splitlines(), "refusal line missing; stderr %r" % res.stderr[-1000:])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt-y", "controller.lock")))
        self.assertEqual(sorted(os.listdir(os.path.join(self.pool, "inbox"))), inbox)
        self.assertEqual(git(self.pool, "rev-parse", "HEAD"), head)

    # item 5 (paired with the refusal of item 3 on the same setup, so it fails where the record is missing)
    def test_same_root_and_symlink_served(self):
        self._init_r1()
        self.assertTrue(os.path.isfile(self._record(self.pool)), "init wrote no record")
        res = self._run("tickets.py", self.r1, "list")
        self.assertEqual(res.returncode, 0, res.stderr[-1000:])
        link = os.path.join(self.tmp, "link")
        os.symlink(self.r1, link)
        res = self._run("tickets.py", link, "list")
        self.assertEqual(res.returncode, 0, res.stderr[-1000:])
        self.assertEqual(self._read(self._record(self.pool)), os.path.realpath(self.r1) + "\n")
        res = self._run("tickets.py", self.r2, "list")
        self.assertEqual(res.returncode, 2, "R2 was served next to R1 and its symlink")

    # item 6
    def test_adoption_of_pool_without_record(self):
        pool2 = os.path.join(self.tmp, "pool2")
        Pool(pool2, remote=None).init()
        rec = self._record(pool2)
        self.assertFalse(os.path.exists(rec), "Pool() without root wrote a record")
        self._configure(self.r2, "wt-y", pool2)
        self._configure(self.r1, "wt-x", pool2)
        res = self._run("tickets.py", self.r2, "list")
        self.assertEqual(res.returncode, 0, res.stderr[-1000:])
        self.assertTrue(os.path.isfile(rec), "first list did not adopt the pool")
        self.assertEqual(self._read(rec), os.path.realpath(self.r2) + "\n")
        res = self._run("tickets.py", self.r1, "list")
        self.assertEqual(res.returncode, 2, "R1 served from a pool adopted by R2; stderr %r" % res.stderr[-500:])
        self.assertEqual(res.stdout, "")
        self.assertEqual(res.stderr.splitlines(), ["tickets: " + self._refusal(pool2, self.r2, self.r1)])


class PoolOwnerRecord(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pool-owner-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pool = os.path.join(self.tmp, "pool")
        self.record = os.path.join(self.pool, ".git", "devloop-root")
        self.one = os.path.join(self.tmp, "one", "app")
        self.two = os.path.join(self.tmp, "two", "app")
        for root in (self.one, self.two):
            os.makedirs(root)

    def read_record(self):
        with open(self.record) as fh:
            return fh.read()

    def test_record_is_not_pool_data(self):
        p = Pool(self.pool, remote=None, root=self.one).init()
        self.assertEqual(p.snapshot().tickets, {})
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.pool, capture_output=True,
                                        text=True, check=True).stdout, "")

    def test_pool_without_git_folder_writes_nothing(self):
        os.makedirs(self.pool)
        Pool(self.pool, remote=None, root=self.one)
        self.assertFalse(os.path.exists(os.path.join(self.pool, ".git")))

    def test_empty_record_is_adopted_again(self):
        Pool(self.pool, remote=None).init()
        open(self.record, "w").close()
        Pool(self.pool, remote=None, root=self.one)
        self.assertEqual(self.read_record(), self.one + "\n")

    def test_unreadable_record_is_adopted_again(self):
        Pool(self.pool, remote=None).init()
        with open(self.record, "wb") as fh:
            fh.write(b"\xff\xfe\n")
        Pool(self.pool, remote=None, root=self.one)
        self.assertEqual(self.read_record(), self.one + "\n")

    def test_pool_without_root_ignores_a_foreign_record(self):
        Pool(self.pool, remote=None, root=self.one).init()
        p = Pool(self.pool, remote=None)
        self.assertEqual(p.snapshot().tickets, {})
        self.assertEqual(self.read_record(), self.one + "\n")


if __name__ == "__main__":
    unittest.main()
