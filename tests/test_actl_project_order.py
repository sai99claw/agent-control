"""Ticket #221 acceptance: an explicitly named project (`actl -C <dir>`, or the session's
CLAUDE_PROJECT_DIR in scripts/session-hook.sh) wins over an AC_ROOT inherited from another project."""
import json
import os
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACTL = os.path.join(REPO, "bin", "actl")
HOOK = os.path.join(REPO, "scripts", "session-hook.sh")


class T221Acceptance(unittest.TestCase):

    def setUp(self):
        self._tmpobj = tempfile.TemporaryDirectory()
        self.tmp = self._tmpobj.name
        self.addCleanup(self._tmpobj.cleanup)
        self.pool_one = os.path.join(self.tmp, "pool-one")
        self.pool_two = os.path.join(self.tmp, "pool-two")
        self.p1 = self._make_project("p1", self.pool_one)
        self.p2 = self._make_project("p2", self.pool_two)

    def _make_project(self, name, pool):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(path, "board"))
        subprocess.run(["git", "init", "-q", path], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(os.path.join(path, "board", "config.json"), "w") as f:
            json.dump({"config_version": 2,
                       "devloop": {"release": "true", "pool": pool}}, f)
        return path

    def _env(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if not (k.startswith("DEVLOOP_") or k.startswith("AC_")
                       or k == "CLAUDE_PROJECT_DIR")}
        env.update(extra)
        return env

    def _run(self, argv, env, stdin=""):
        return subprocess.run(argv, env=env, cwd=self.tmp, input=stdin,
                              capture_output=True, text=True, timeout=60)

    def test_item1_explicit_C_beats_inherited_AC_ROOT(self):
        p2_real = os.path.realpath(self.p2)
        env = self._env(AC_ROOT=self.p1)
        r = self._run(["sh", ACTL, "-C", self.p2, "version"], env)
        self.assertEqual(r.returncode, 0, "actl -C P2 version rc")
        lines = r.stdout.splitlines()
        self.assertIn("AC_ROOT=" + p2_real, lines,
                      "actl -C P2 version must report AC_ROOT=<P2>")
        r = self._run(["sh", ACTL, "-C", self.p2, "check"], env)
        self.assertEqual(r.returncode, 0, "actl -C P2 check rc (stderr: %s)" % r.stderr[-400:])
        self.assertEqual(r.stdout, "ok %s\n" % p2_real,
                         "actl -C P2 check must print exactly ok <P2>")

    def test_item2_missing_C_dir_fails_even_with_AC_ROOT(self):
        missing = os.path.join(self.tmp, "missing")
        env = self._env(AC_ROOT=self.p1)
        r = self._run(["sh", ACTL, "-C", missing, "check"], env)
        self.assertEqual(r.returncode, 2, "actl -C <missing> check rc")
        self.assertEqual(r.stdout, "", "nothing on stdout")
        self.assertIn("actl: -C %s: no such directory" % missing,
                      r.stderr.splitlines(), "stderr line naming the missing -C dir")

    def test_item4_hook_prefers_CLAUDE_PROJECT_DIR(self):
        env = self._env(AC_ROOT=self.p1, CLAUDE_PROJECT_DIR=self.p2)
        r = self._run(["sh", HOOK], env, stdin="")
        self.assertEqual(r.returncode, 0, "session hook rc")
        self.assertIn("no ticket pool at %s" % self.pool_two, r.stdout,
                      "hook must read P2's pool")
        self.assertNotIn("pool-one", r.stdout, "hook must not read P1's pool")


if __name__ == "__main__":
    unittest.main()
