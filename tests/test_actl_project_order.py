"""Ticket #221 acceptance: an explicitly named project (`actl -C <dir>`) or the main session's
CLAUDE_PROJECT_DIR wins over an KEEPDAG_ROOT inherited from another project; a devloop agent
(DEVLOOP_ROLE set) keeps the KEEPDAG_ROOT devloop gave it. actl and scripts/session-hook.sh share the
one rule (scripts/wtbase.sh keepdag_project_root)."""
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
               if not (k.startswith("DEVLOOP_") or k.startswith("KEEPDAG_")
                       or k == "CLAUDE_PROJECT_DIR")}
        env.update(extra)
        return env

    def _run(self, argv, env, stdin=""):
        return subprocess.run(argv, env=env, cwd=self.tmp, input=stdin,
                              capture_output=True, text=True, timeout=60)

    def test_item1_explicit_C_beats_inherited_AC_ROOT(self):
        p2_real = os.path.realpath(self.p2)
        env = self._env(KEEPDAG_ROOT=self.p1)
        r = self._run(["sh", ACTL, "-C", self.p2, "version"], env)
        self.assertEqual(r.returncode, 0, "actl -C P2 version rc")
        lines = r.stdout.splitlines()
        self.assertIn("KEEPDAG_ROOT=" + p2_real, lines,
                      "actl -C P2 version must report KEEPDAG_ROOT=<P2>")
        r = self._run(["sh", ACTL, "-C", self.p2, "check"], env)
        self.assertEqual(r.returncode, 0, "actl -C P2 check rc (stderr: %s)" % r.stderr[-400:])
        self.assertEqual(r.stdout, "ok %s\n" % p2_real,
                         "actl -C P2 check must print exactly ok <P2>")

    def test_item2_missing_C_dir_fails_even_with_AC_ROOT(self):
        missing = os.path.join(self.tmp, "missing")
        env = self._env(KEEPDAG_ROOT=self.p1)
        r = self._run(["sh", ACTL, "-C", missing, "check"], env)
        self.assertEqual(r.returncode, 2, "actl -C <missing> check rc")
        self.assertEqual(r.stdout, "", "nothing on stdout")
        self.assertIn("actl: -C %s: no such directory" % missing,
                      r.stderr.splitlines(), "stderr line naming the missing -C dir")

    def test_item4_hook_prefers_CLAUDE_PROJECT_DIR(self):
        env = self._env(KEEPDAG_ROOT=self.p1, CLAUDE_PROJECT_DIR=self.p2)
        r = self._run(["sh", HOOK], env, stdin="")
        self.assertEqual(r.returncode, 0, "session hook rc")
        self.assertIn("no ticket pool at %s" % self.pool_two, r.stdout,
                      "hook must read P2's pool")
        self.assertNotIn("pool-one", r.stdout, "hook must not read P1's pool")

    def test_hook_and_actl_resolve_a_ticket_worktree_to_its_main_repository(self):
        """Without -C, KEEPDAG_ROOT or CLAUDE_PROJECT_DIR both take the main repository root of the
        cwd's git tree (one shared rule, scripts/wtbase.sh keepdag_project_root), not the worktree."""
        git = ["git", "-C", self.p1, "-c", "user.name=t", "-c", "user.email=t@t"]
        with open(os.path.join(self.p1, "board", "config.json"), "w") as f:
            json.dump({"config_version": 2,
                       "devloop": {"release": "true", "pool": os.path.join(self.tmp, "pool-wt")}}, f)
        subprocess.run(git + ["add", "-A"], check=True, capture_output=True)
        subprocess.run(git + ["commit", "-q", "-m", "c"], check=True, capture_output=True)
        wt = os.path.join(self.tmp, "p1-wt")
        subprocess.run(git + ["worktree", "add", "-q", wt], check=True, capture_output=True)
        # the main checkout's working copy names pool-one; the worktree's committed copy pool-wt
        with open(os.path.join(self.p1, "board", "config.json"), "w") as f:
            json.dump({"config_version": 2, "devloop": {"release": "true", "pool": self.pool_one}}, f)
        env = self._env()
        r = subprocess.run(["sh", HOOK], env=env, cwd=os.path.join(wt, "board"), input="",
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no ticket pool at %s" % self.pool_one, r.stdout)
        self.assertNotIn("pool-wt", r.stdout)
        r = subprocess.run(["sh", ACTL, "version"], env=env, cwd=os.path.join(wt, "board"),
                           capture_output=True, text=True, timeout=60)
        self.assertIn("KEEPDAG_ROOT=" + os.path.realpath(self.p1), r.stdout.splitlines())

    def test_hook_normalises_CLAUDE_PROJECT_DIR_like_actl(self):
        link = os.path.join(self.tmp, "link-to-p2")
        os.symlink(self.p2, link)
        env = self._env(CLAUDE_PROJECT_DIR=link)
        r = self._run(["sh", ACTL, "version"], env)
        self.assertIn("KEEPDAG_ROOT=" + os.path.realpath(self.p2), r.stdout.splitlines())
        r = self._run(["sh", HOOK], env, stdin="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no ticket pool at %s" % self.pool_two, r.stdout)
        r = self._run(["sh", HOOK], self._env(CLAUDE_PROJECT_DIR=os.path.join(self.tmp, "missing"),
                                              KEEPDAG_ROOT=self.p1), stdin="")
        self.assertEqual((r.returncode, r.stdout), (0, ""), "a missing named project prints nothing")

    def test_actl_main_session_CLAUDE_PROJECT_DIR_beats_inherited_AC_ROOT(self):
        """The same order as the hook (test_item4_hook_prefers_CLAUDE_PROJECT_DIR)."""
        p2 = os.path.realpath(self.p2)
        r = self._run(["sh", ACTL, "version"], self._env(KEEPDAG_ROOT=os.path.realpath(self.p1), CLAUDE_PROJECT_DIR=p2))
        self.assertIn("KEEPDAG_ROOT=" + p2, r.stdout.splitlines())
        r = self._run(["sh", ACTL, "check"], self._env(KEEPDAG_ROOT=self.p1, CLAUDE_PROJECT_DIR=self.p2))
        self.assertEqual((r.returncode, r.stdout), (0, "ok %s\n" % p2), r.stderr[-400:])

    def test_actl_agent_with_DEVLOOP_ROLE_uses_AC_ROOT(self):
        p1 = os.path.realpath(self.p1)
        env = self._env(KEEPDAG_ROOT=self.p1, CLAUDE_PROJECT_DIR=os.path.realpath(self.p2), DEVLOOP_ROLE="worker")
        r = self._run(["sh", ACTL, "version"], env)
        self.assertIn("KEEPDAG_ROOT=" + p1, r.stdout.splitlines())
        r = self._run(["sh", ACTL, "-C", self.p2, "version"], env)
        self.assertIn("KEEPDAG_ROOT=" + os.path.realpath(self.p2), r.stdout.splitlines(), "-C still wins")

    def test_actl_normalises_AC_ROOT_and_names_a_missing_one(self):
        link = os.path.join(self.tmp, "link-to-p1")
        os.symlink(self.p1, link)
        r = self._run(["sh", ACTL, "version"], self._env(KEEPDAG_ROOT=link))
        self.assertIn("KEEPDAG_ROOT=" + os.path.realpath(self.p1), r.stdout.splitlines())
        missing = os.path.join(self.tmp, "missing")
        r = self._run(["sh", ACTL, "check"], self._env(KEEPDAG_ROOT=missing))
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("actl: KEEPDAG_ROOT=%s: no such directory" % missing, r.stderr.splitlines())

    def test_hook_without_CLAUDE_PROJECT_DIR_reads_AC_ROOT(self):
        r = self._run(["sh", HOOK], self._env(KEEPDAG_ROOT=os.path.realpath(self.p1)), stdin="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pool-one", r.stdout)


class ActlVersionLine(unittest.TestCase):
    """`actl version` starts with `version=<VERSION>`, the release this clone is (docs/RELEASING.md),
    and still prints the lines other tests read after it."""

    def test_first_line_is_the_VERSION_file(self):
        with open(os.path.join(REPO, "VERSION")) as f:
            version = f.read().strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$", "VERSION is one X.Y.Z line")
        env = {k: v for k, v in os.environ.items()
               if not (k.startswith("DEVLOOP_") or k.startswith("KEEPDAG_") or k == "CLAUDE_PROJECT_DIR")}
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(["sh", ACTL, "version"], env=env, cwd=tmp,
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], "version=" + version)
        self.assertEqual([line.split("=", 1)[0] for line in lines[1:]],
                         ["KEEPDAG_HOME", "keepdag_sha", "KEEPDAG_ROOT", "KEEPDAG_CODE_ROOT"])
        self.assertIn("KEEPDAG_ROOT=(none)", lines)


if __name__ == "__main__":
    unittest.main()
