"""Units of the pool owner record (#223): <pool>/.git/devloop-root, written by Pool.init and by
adoption, checked by Pool(root=...), never touched by a Pool built without a root."""

import os
import shutil
import subprocess
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import GitIsolatedCase  # noqa: E402
from core import config as config_mod  # noqa: E402
from core.pool import Pool, PoolError  # noqa: E402


def head(path):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, check=True, capture_output=True,
                          text=True).stdout.strip()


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

    def test_init_with_root_writes_the_record(self):
        Pool(self.pool, remote=None, root=self.one).init()
        self.assertEqual(self.read_record(), self.one + "\n")

    def test_init_without_root_writes_no_record(self):
        Pool(self.pool, remote=None).init()
        self.assertFalse(os.path.exists(self.record))

    def test_record_is_not_pool_data(self):
        p = Pool(self.pool, remote=None, root=self.one).init()
        self.assertEqual(p.snapshot().tickets, {})
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.pool, capture_output=True,
                                        text=True, check=True).stdout, "")

    def test_pool_without_git_folder_writes_nothing(self):
        os.makedirs(self.pool)
        Pool(self.pool, remote=None, root=self.one)
        self.assertFalse(os.path.exists(os.path.join(self.pool, ".git")))

    def test_adoption_writes_the_record_once(self):
        Pool(self.pool, remote=None).init()
        Pool(self.pool, remote=None, root=self.two)
        self.assertEqual(self.read_record(), self.two + "\n")
        Pool(self.pool, remote=None, root=self.two)
        self.assertEqual(self.read_record(), self.two + "\n")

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

    def test_other_root_is_refused_and_nothing_changes(self):
        Pool(self.pool, remote=None, root=self.one).init()
        before = head(self.pool)
        with self.assertRaises(PoolError) as cm:
            Pool(self.pool, remote=None, root=self.two)
        self.assertEqual(str(cm.exception), (
            "the pool %s is recorded for the project at %s (%s), not for %s: two projects must not share a pool; "
            "set devloop.pool in %s/board/config.json to a pool of its own, or remove %s if %s is that project moved"
            % (self.pool, self.one, self.record, self.two, self.two, self.record, self.two)))
        self.assertEqual(self.read_record(), self.one + "\n")
        self.assertEqual(head(self.pool), before)

    def test_pool_without_root_ignores_a_foreign_record(self):
        Pool(self.pool, remote=None, root=self.one).init()
        p = Pool(self.pool, remote=None)
        self.assertEqual(p.snapshot().tickets, {})
        self.assertEqual(self.read_record(), self.one + "\n")

    def test_pool_for_passes_the_realpath_of_the_root(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(self.one, link)
        cfg = types.SimpleNamespace(pool_path=self.pool, pool_branch="main", pool_remote=None, root=link,
                                    values={}, worktree_root=os.path.join(self.tmp, "wt"))
        Pool(self.pool, remote=None).init()
        p = config_mod.pool_for(cfg)
        self.assertEqual(p.root, self.one)
        self.assertEqual(self.read_record(), self.one + "\n")
