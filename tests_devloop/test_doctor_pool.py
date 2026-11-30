"""#226: `actl doctor` warns when the pool lies inside agent-control's checkout and has no remote.

The fixture is a copy of agent-control in a temp folder, so the pool lies inside a checkout that is
not the tree under test. Run: cd tests_devloop && python3 -m unittest test_doctor_pool"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from loop_harness import HOME, GitIsolatedCase, git
from core.pool import Pool

FAKE_AGENT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_agent.py")


class T226Acceptance(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="doctor-pool-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ac = os.path.join(self.tmp, "ac")
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for sub in ("devloop", "scripts", "bin"):
            shutil.copytree(os.path.join(HOME, sub), os.path.join(self.ac, sub), ignore=ignore)
        git(self.ac, "init", "-q", "-b", "main")
        git(self.ac, "add", "-A")
        git(self.ac, "commit", "-q", "-m", "copy")
        self.home = os.path.realpath(self.ac)
        self.proj = os.path.join(self.tmp, "one")
        os.makedirs(os.path.join(self.proj, "board"))
        agent = [sys.executable, FAKE_AGENT, "--model", "fake"]
        self.loop = {"release": "true", "notify": "true",
                     "agents": {role: agent for role in (
                         "creator", "worker", "worker_simple", "verifier", "reviewer", "fixer",
                         "consolidator", "consolidator_peer")}}
        self.write_config()
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "init")
        self.pool = os.path.join(self.ac, "pools", "one")
        Pool(self.pool, remote=None).init()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("DEVLOOP_") and k != "AC_ROOT"}
        self.env.update(AC_COOLDOWN_FILE=os.path.join(self.tmp, "cooldown.json"),
                        AC_ACCOUNTS_DIR=os.path.join(self.tmp, "accounts"),
                        AC_MACHINE_DIR=os.path.join(self.tmp, "machine"))

    def write_config(self):
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump({"config_version": 2, "devloop": self.loop}, fh)

    def doctor(self):
        res = subprocess.run(["sh", os.path.join(self.ac, "bin", "actl"), "-C", self.proj, "doctor"],
                             env=self.env, capture_output=True, text=True, timeout=120)
        return res.returncode, res.stdout

    def row(self, pool):
        h = self.home
        return ("warning: the pool %s is inside agent-control's checkout %s and has no remote: a git "
                "clean -x in %s deletes it with its tickets and memory  -> fix: give it a remote "
                "(git -C %s remote add origin <url>, then push), or set devloop.pool to a folder "
                "outside %s" % (pool, h, h, pool, h))

    def test_default_pool_inside_checkout_without_remote_warns_once(self):
        code, out = self.doctor()
        self.assertEqual(out.splitlines().count(self.row(self.pool)), 1, out)
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(os.path.join(self.pool, ".git", "devloop-root")))

    def test_no_row_once_the_pool_has_a_remote(self):
        bare = os.path.join(self.tmp, "bare.git")
        git(self.tmp, "init", "-q", "--bare", bare)
        git(self.pool, "remote", "add", "origin", bare)
        code, out = self.doctor()
        self.assertNotIn("is inside agent-control's checkout", out)
        self.assertEqual(code, 0, out)

    def test_no_row_for_a_pool_outside_the_checkout(self):
        outside = os.path.join(self.tmp, "outside")
        Pool(outside, remote=None).init()
        self.loop["pool"] = outside
        self.write_config()
        code, out = self.doctor()
        self.assertNotIn("is inside agent-control's checkout", out)
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
