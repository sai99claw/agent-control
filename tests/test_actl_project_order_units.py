import os, subprocess, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _env(**kw):
    e = {k: v for k, v in os.environ.items()
         if not k.startswith(("DEVLOOP_", "AC_")) and k != "CLAUDE_PROJECT_DIR"}
    e.update(kw)
    return e


class ProjectOrderUnits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = {}
        for n in ("one", "two"):
            d = os.path.realpath(os.path.join(self.tmp.name, n))
            os.makedirs(os.path.join(d, "board"))
            subprocess.run(["git", "init", "-q", d], check=True)
            with open(os.path.join(d, "board", "config.json"), "w") as f:
                f.write('{"config_version": 2, "devloop": {"release": "true", "pool": "%s/pool-%s"}}' % (self.tmp.name, n))
            self.p[n] = d

    def version(self, **kw):
        r = subprocess.run(["sh", os.path.join(ROOT, "bin", "actl"), "version"], env=_env(**kw),
                           capture_output=True, text=True, cwd=self.tmp.name)
        return r.stdout

    def test_ac_root_beats_claude_project_dir(self):
        out = self.version(AC_ROOT=self.p["one"], CLAUDE_PROJECT_DIR=self.p["two"])
        self.assertIn("AC_ROOT=" + self.p["one"], out.splitlines())

    def test_claude_project_dir_alone(self):
        out = self.version(CLAUDE_PROJECT_DIR=self.p["two"])
        self.assertIn("AC_ROOT=" + self.p["two"], out.splitlines())

    def test_hook_without_claude_project_dir_reads_ac_root(self):
        r = subprocess.run(["sh", os.path.join(ROOT, "scripts", "session-hook.sh")],
                           env=_env(AC_ROOT=self.p["one"]), capture_output=True, text=True,
                           input="", cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0)
        self.assertIn("pool-one", r.stdout)
