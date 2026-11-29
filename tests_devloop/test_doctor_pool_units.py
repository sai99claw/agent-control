"""#226: unit tests of devloop/doctor.py pool_rows on stand-in paths.
Run: cd tests_devloop && python3 -m unittest test_doctor_pool_units"""

import json
import os
import shutil
import sys
import tempfile
import unittest

from loop_harness import LOOP, GitIsolatedCase, git
from core.pool import Pool

sys.path.insert(0, os.path.join(os.path.dirname(LOOP), "scripts"))
import doctor  # noqa: E402


class PoolRowsTest(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pool-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "ac")
        self.proj = os.path.join(self.tmp, "one")
        os.makedirs(os.path.join(self.proj, "board"))
        os.makedirs(self.home)

    def configure(self, **loop):
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "devloop": loop}, fh)

    def rows(self):
        return doctor.pool_rows(self.proj, home=self.home)

    def test_pool_inside_home_without_remote_warns(self):
        pool = os.path.join(self.home, "pools", "one")
        Pool(pool, remote=None).init()
        self.configure(pool=pool, pool_remote="up")
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        severity, text, fix = rows[0]
        self.assertEqual(severity, "warning")
        self.assertEqual(text, "the pool %s is inside agent-control's checkout %s and has no remote: a git "
                         "clean -x in %s deletes it with its tickets and memory" % (pool, self.home, self.home))
        self.assertEqual(fix, "give it a remote (git -C %s remote add up <url>, then push), or set "
                         "devloop.pool to a folder outside %s" % (pool, self.home))

    def test_null_pool_remote_counts_as_none_and_names_origin(self):
        pool = os.path.join(self.home, "p")
        Pool(pool, remote=None).init()
        git(pool, "remote", "add", "origin", os.path.join(self.tmp, "nowhere.git"))
        self.configure(pool=pool, pool_remote=None)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertIn("remote add origin <url>", rows[0][2])

    def test_pool_equal_to_home_through_a_symlink_warns(self):
        Pool(self.home, remote=None).init()
        link = os.path.join(self.tmp, "link")
        os.symlink(self.home, link)
        self.configure(pool=link)
        self.assertEqual(len(self.rows()), 1)

    def test_pool_with_its_remote_gives_no_row(self):
        pool = os.path.join(self.home, "pools", "one")
        Pool(pool, remote=None).init()
        git(pool, "remote", "add", "origin", os.path.join(self.tmp, "bare.git"))
        self.configure(pool=pool)
        self.assertEqual(self.rows(), [])

    def test_pool_outside_home_gives_no_row(self):
        pool = os.path.join(self.tmp, "ac-other", "pool")     # a sibling sharing the prefix "ac"
        Pool(pool, remote=None).init()
        self.configure(pool=pool)
        self.assertEqual(self.rows(), [])

    def test_pool_without_git_gives_no_row_and_writes_nothing(self):
        pool = os.path.join(self.home, "pools", "one")
        self.configure(pool=pool)
        self.assertEqual(self.rows(), [])
        self.assertFalse(os.path.exists(pool))

    def test_check_writes_no_pool_record(self):
        pool = os.path.join(self.home, "pools", "one")
        Pool(pool, remote=None).init()
        self.configure(pool=pool)
        self.rows()
        self.assertFalse(os.path.exists(os.path.join(pool, ".git", "devloop-root")))

    def test_settings_that_do_not_load_give_no_row(self):
        self.configure(machine_slots=0)
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
