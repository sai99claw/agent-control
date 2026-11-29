"""rehearse: `actl doctor --rehearse` runs preflight and one test run per layer in a fresh worktree
under each agent environment (plain, and each account an adapter command selects)."""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, HOME, LOOP, ROLES, LoopCase, git  # noqa: E402,F401
from core import osx  # noqa: E402


class T216Acceptance(LoopCase):

    RUN_PY = r'''import json, os, sys
ids = sys.argv[1:]   # testiface: sh -c '<cmd> "$@"' ac-test <ids>
json.dump({"schema": 1, "ids": [{"id": i, "status": "pass"} for i in ids], "environment_suspect": []},
          open(os.path.join(os.environ["AC_TEST_OUT"], "result.json"), "w"))
sys.exit(0)
'''

    PREFLIGHT_PY = r'''import os, sys
home = os.environ.get("HOME", "").rstrip("/")
sys.exit(1 if home.endswith("/agy/a1") and FAIL_AGY else 0)
'''

    TRIP = '#!/bin/sh\necho "$0 $*" >> %s\nexit 97\n'

    def setUp(self):
        super().setUp()
        self.reg = self.env["AC_ACCOUNTS_DIR"]
        self.agy_dir = os.path.join(self.reg, "agy", "a1")
        os.makedirs(self.agy_dir)
        self._account({"cli": "agy", "kind": "login"})
        with open(os.path.join(self.agy_dir, "state.json"), "w") as fh:
            fh.write("{}\n")                      # looks logged in to the agy CLI
        scripts = os.path.join(self.tmp, "t216-scripts")
        os.makedirs(scripts)
        self.run_script = os.path.join(scripts, "run.py")
        with open(self.run_script, "w") as fh:
            fh.write(self.RUN_PY)
        self.preflight_script = os.path.join(scripts, "preflight.py")
        self._preflight(fail_agy=True)
        # tripwires: a real agy / claude / codex must never start
        self.trip_file = os.path.join(self.tmp, "tripwire.txt")
        trip_bin = os.path.join(self.tmp, "trip-bin")
        os.makedirs(trip_bin)
        for name in ("agy", "claude", "codex"):
            path = os.path.join(trip_bin, name)
            with open(path, "w") as fh:
                fh.write(self.TRIP % self.trip_file)
            os.chmod(path, 0o755)
        self.env["PATH"] = trip_bin + os.pathsep + self.env["PATH"]
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"] = {"preflight": "python3 %s" % self.preflight_script,
                        "run": "python3 %s" % self.run_script}
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        self.config(rehearse_ids={"unit": "t_ok"})
        self.wt_root = os.path.join(self.tmp, "wt")
        self.rehearse_tree = os.path.join(self.wt_root, "rehearse")
        self.main_sha = git(self.proj, "rev-parse", "main")

    # ------------------------------------------------------------ helpers

    def _account(self, data):
        with open(os.path.join(self.agy_dir, "account.json"), "w") as fh:
            json.dump(data, fh)

    def _preflight(self, fail_agy):
        with open(self.preflight_script, "w") as fh:
            fh.write(self.PREFLIGHT_PY.replace("FAIL_AGY", "True" if fail_agy else "False"))

    def _agents(self, **roles):
        agents = {r: AGENT for r in ROLES}
        agents.update(roles)
        self.config(agents=agents)

    def _doctor(self, *args, actl=False):
        if actl:
            cmd = [os.path.join(HOME, "bin", "actl"), "doctor"] + list(args)
        else:
            cmd = ["python3", os.path.join(LOOP, "doctor.py")] + list(args)
        res = subprocess.run(cmd, cwd=self.proj, env=self.env, capture_output=True, text=True, timeout=300)
        return res, res.stdout.splitlines()

    def _tripwire(self):
        if not os.path.exists(self.trip_file):
            return ""
        with open(self.trip_file) as fh:
            return fh.read()

    def _counters(self):
        return sorted(n for n in os.listdir(os.path.dirname(self.plan_path)) if n.startswith("count-"))

    def _tree_line(self, lines):
        want = ["rehearse: worktree %s at main %s" % (p, self.main_sha[:12])
                for p in (self.rehearse_tree, os.path.realpath(self.rehearse_tree))]
        return [l for l in lines if l in want]

    def _block(self, lines, head_prefix):
        """The lines of the environment block whose header starts with head_prefix: [header, steps...]."""
        for i, line in enumerate(lines):
            if line.startswith(head_prefix):
                out = [line]
                for nxt in lines[i + 1:]:
                    if not nxt.startswith("  "):
                        break
                    out.append(nxt)
                return out
        return None

    # ------------------------------------------------------------ item 1

    def test_worktree_made_at_main_and_removed(self):
        self._agents()
        plain, plain_lines = self._doctor()
        res, lines = self._doctor("--rehearse")
        self.assertEqual(len(self._tree_line(lines)), 1,
                         "one line 'rehearse: worktree <wt>/rehearse at main <sha12>' (rc %d)" % res.returncode)
        n = len(plain_lines)
        self.assertGreater(n, 0)
        self.assertEqual(lines[:n], plain_lines, "doctor's usual output comes first")
        self.assertFalse(os.path.exists(self.rehearse_tree), "the rehearsal worktree is removed")
        self.assertNotIn("rehearse", git(self.proj, "worktree", "list"))

    def test_setup_failure(self):
        self._agents()
        self.config(worktree_setup="exit 3")
        res, lines = self._doctor("--rehearse")
        setup = [l for l in lines if l.startswith("rehearse: devloop.worktree_setup failed: ")]
        self.assertEqual(len(setup), 1, "the setup line (rc %d)" % res.returncode)
        self.assertEqual(res.returncode, 1)
        self.assertEqual([l for l in lines if l.startswith("environment ")], [], "no environment rehearsed")
        self.assertFalse(os.path.exists(self.rehearse_tree), "the rehearsal worktree is removed")

    # ------------------------------------------------------------ item 2

    def test_rehearse_ids_check(self):
        from core import config as cfgmod
        self.assertTrue("rehearse_ids" in cfgmod.DEFAULTS, "devloop.rehearse_ids is a known key")
        self.assertIsNone(cfgmod.DEFAULTS["rehearse_ids"])
        for good in (None, {"unit": "test_event"},
                     {"unit": "test_event", "browser": "browser:chromium:test_login"}):
            self.config(rehearse_ids=good)
            cfgmod.Config(self.proj)
        bad_values = [5, {}, [], "unit", True, {"": "x"}, {"unit": ""}, {"unit": 3},
                      {"unit": ["a"]}, {"unit": None}, ["unit", "t"]]
        for bad in bad_values:
            self.config(rehearse_ids=bad)
            with self.assertRaises(osx.OSFailure, msg=json.dumps(bad)) as cm:
                cfgmod.Config(self.proj)
            self.assertIn("devloop.rehearse_ids", str(cm.exception), json.dumps(bad))

    def test_rehearse_ids_bad_cli(self):
        self._agents()
        self.config(rehearse_ids=5)
        res, lines = self._doctor("--rehearse")
        self.assertEqual(res.returncode, 2)
        self.assertTrue(any("devloop.rehearse_ids" in l for l in (res.stdout + res.stderr).splitlines()),
                        "a line names devloop.rehearse_ids")
        self.assertFalse(os.path.exists(self.rehearse_tree))

    def test_nothing_to_run(self):
        self._agents()
        self.config(rehearse_ids=None, base_tests=None)
        res, lines = self._doctor("--rehearse")
        block = self._block(lines, "environment plain (HOME=")
        self.assertIsNotNone(block, "a plain environment block (rc %d)" % res.returncode)
        self.assertIn("  preflight: ok", block)
        self.assertIn("  run: nothing to run (set devloop.rehearse_ids)", block)
        self.assertEqual([l for l in block if l.startswith("  run ")], [], "no run step")

    # ------------------------------------------------------------ items 3-6

    def test_plain_and_account(self):
        self._agents(verifier={"accounts": ["agy/*"]})
        res, lines = self._doctor("--rehearse")
        envs = [l for l in lines if l.startswith("environment ")]
        self.assertEqual(len(envs), 2, "two environments (rc %d)" % res.returncode)
        home = self.env.get("HOME", "")
        self.assertEqual(envs[0], "environment plain (HOME=%s): ok" % home)
        self.assertEqual(envs[1], "environment agy/a1 (HOME=%s): failed" % self.agy_dir)
        plain = self._block(lines, "environment plain ")
        self.assertEqual(plain[1:], ["  preflight: ok", "  run unit (t_ok): ok"])
        agy = self._block(lines, "environment agy/a1 ")
        self.assertEqual(len(agy), 3, agy)
        self.assertTrue(agy[1].startswith("  preflight: "), agy[1])
        self.assertNotEqual(agy[1], "  preflight: ok")
        self.assertIn("(log ", agy[1], "a step that is not green names its log folder")
        self.assertEqual(agy[2], "  run unit (t_ok): ok", "each step runs whatever the earlier steps gave")
        self.assertEqual(lines[-1], "actl doctor --rehearse: 1 of 2 environments failed")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(self._tripwire(), "", "no real agy/claude/codex started")
        self.assertEqual(self._counters(), [], "no agent command started")
        self.assertFalse(os.path.exists(self.rehearse_tree))

    def test_account_refused(self):
        self._account({"cli": "agy", "kind": "login", "enabled": False})
        adapter = os.path.join(HOME, "devloop", "adapters", "agy")
        self._agents(verifier=[[adapter, "--account", "agy/a1"]])
        res, lines = self._doctor("--rehearse")
        refused = [l for l in lines if l.startswith("environment agy/a1: cannot run: agy/a1 is not logged in:")]
        self.assertEqual(len(refused), 1, "the refusal line (rc %d)" % res.returncode)
        self.assertEqual(res.returncode, 1)
        self.assertTrue(any(l == "environment plain (HOME=%s): ok" % self.env.get("HOME", "") for l in lines),
                        "the plain environment is still rehearsed")
        self.assertEqual(self._tripwire(), "")

    # ------------------------------------------------------------ item 7

    def test_all_pass_through_actl(self):
        self._preflight(fail_agy=False)
        self._agents(verifier={"accounts": ["agy/*"]})
        res, lines = self._doctor("--rehearse", actl=True)
        self.assertEqual(len(self._tree_line(lines)), 1, "the worktree line (rc %d)" % res.returncode)
        self.assertEqual([l for l in lines if l.startswith("environment ")],
                         ["environment plain (HOME=%s): ok" % self.env.get("HOME", ""),
                          "environment agy/a1 (HOME=%s): ok" % self.agy_dir])
        self.assertEqual(lines[-1], "actl doctor --rehearse: 2 environments passed")
        self.assertEqual(res.returncode, 0)
        self.assertEqual(self._tripwire(), "")
        self.assertFalse(os.path.exists(self.rehearse_tree))

    def test_no_main_branch(self):
        self._agents()
        res, lines = self._doctor("--rehearse")
        self.assertEqual(len(self._tree_line(lines)), 1, "with main the rehearsal starts (rc %d)" % res.returncode)
        self.config(main_branch="no-such-branch")
        res, lines = self._doctor("--rehearse")
        self.assertEqual(res.returncode, 2)
        self.assertEqual([l for l in lines if l.startswith("environment ")], [])
        self.assertFalse(os.path.exists(self.rehearse_tree))

    # ------------------------------------------------------------ item 9

    def test_readme(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        heads = [l for l in text.splitlines() if l.startswith("## ")]
        title = "## Rehearsal (`actl doctor --rehearse`)"
        self.assertIn(title, heads)
        i = heads.index(title)
        self.assertTrue(heads[i - 1].startswith("## Doctor"), heads[i - 1])
        self.assertEqual(heads[i + 1], "## Running the controller and the board as a service")
        section = text.split(title, 1)[1].split("\n## ", 1)[0]
        for word in ("rehearse_ids", "plain", "agy", "claude", "codex", "environments passed",
                     "environments failed"):
            self.assertIn(word, section, word)
        bullets = [l for l in text.splitlines() if l.startswith("- ")]
        names = [b for b in bullets if b.startswith(("- Accounts that need a human:",
                                                      "- Rehearsing agent environments:",
                                                      "- Changing a chain:"))]
        self.assertEqual([n.split(":")[0] for n in names],
                         ["- Accounts that need a human", "- Rehearsing agent environments", "- Changing a chain"])
        a = bullets.index(names[0])
        self.assertEqual(bullets[a + 1], names[1], "the rehearsal bullet right after Accounts that need a human")
        self.assertEqual(bullets[a + 2], names[2], "Changing a chain right after the rehearsal bullet")
        porting = text.split("- Rehearsing agent environments:", 1)[1].split("\n- ", 1)[0]
        self.assertIn("accounts", porting)
        with open(os.path.join(HOME, "README.md")) as fh:
            quick = fh.read().splitlines()
        doc = [k for k, l in enumerate(quick) if l.strip().startswith("actl doctor") and "--rehearse" not in l]
        self.assertTrue(doc, "README.md has the actl doctor line")
        self.assertTrue(quick[doc[0] + 1].strip().startswith("actl doctor --rehearse"),
                        "actl doctor --rehearse right after the actl doctor line")


class T217Acceptance(LoopCase):
    """Gitignored files (.env* by default) in the main checkout that the rehearsal worktree lacks."""

    RUN_PY = r'''import json, os, sys
ids = sys.argv[1:]
json.dump({"schema": 1, "ids": [{"id": i, "status": "pass"} for i in ids], "environment_suspect": []},
          open(os.path.join(os.environ["AC_TEST_OUT"], "result.json"), "w"))
sys.exit(0)
'''
    MARK = " is gitignored and in the main checkout but not in devloop's worktrees"
    WEB = "web/.env.development.local"

    def setUp(self):
        super().setUp()
        scripts = os.path.join(self.tmp, "t217-scripts")
        os.makedirs(scripts)
        run_script = os.path.join(scripts, "run.py")
        with open(run_script, "w") as fh:
            fh.write(self.RUN_PY)
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"] = {"preflight": "python3 -c pass", "run": "python3 %s" % run_script}
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        self.config(rehearse_ids={"unit": "t_ok"}, agents={r: AGENT for r in ROLES})
        with open(os.path.join(self.proj, ".gitignore"), "w") as fh:
            fh.write(".env*\nnode_modules/\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "ignore env and node_modules")
        for rel in (self.WEB, ".env", "node_modules/x/.env"):
            full = os.path.join(self.proj, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write("SECRET=1\n")
        self.rehearse_tree = os.path.join(self.tmp, "wt", "rehearse")

    # ------------------------------------------------------------ helpers

    def _doctor(self):
        cmd = ["python3", os.path.join(LOOP, "doctor.py"), "--rehearse"]
        res = subprocess.run(cmd, cwd=self.proj, env=self.env, capture_output=True, text=True, timeout=300)
        return res, res.stdout.splitlines()

    def _row(self, rel):
        return ("warning: %s is gitignored and in the main checkout but not in devloop's worktrees after "
                "devloop.worktree_setup: builds and tests in agent worktrees run without it  -> fix: copy it "
                "in devloop.worktree_setup, or commit a default the tests can use" % rel)

    def _rows(self, lines):
        return [l for l in lines if self.MARK in l]

    def _check_run(self, res, lines, want):
        """The rows equal the rows for `want` (in order), the rehearsal ran, rc 0."""
        rows = self._rows(lines)
        self.assertEqual(rows, [self._row(r) for r in want], "rc %d" % res.returncode)
        self.assertEqual(res.returncode, 0, "the rows never change the exit code")
        envs = [i for i, l in enumerate(lines) if l.startswith("environment ")]
        self.assertTrue(envs, "an environment is rehearsed")
        self.assertEqual(lines[envs[0]], "environment plain (HOME=%s): ok" % self.env.get("HOME", ""))
        trees = [i for i, l in enumerate(lines) if l.startswith("rehearse: worktree ")]
        self.assertEqual(len(trees), 1)
        for row in rows:
            k = lines.index(row)
            self.assertTrue(trees[0] < k < envs[0], "the row is after the setup and before the first environment")
        self.assertFalse(os.path.exists(self.rehearse_tree), "the rehearsal worktree is removed")

    # ------------------------------------------------------------ item 2

    def test_default_rows_in_git_order(self):
        res, lines = self._doctor()
        self._check_run(res, lines, [".env", self.WEB])
        self.assertEqual([l for l in lines if "node_modules" in l], [], "ignored folders are not looked into")

    # ------------------------------------------------------------ item 3

    def test_setup_copy_gives_no_row(self):
        self.config(worktree_setup='mkdir -p web && cp "$AC_ROOT/web/.env.development.local" web/')
        res, lines = self._doctor()
        self._check_run(res, lines, [".env"])

    def test_empty_list_turns_check_off(self):
        res, lines = self._doctor()
        self._check_run(res, lines, [".env", self.WEB])    # anchor: the check is on by default
        self.config(rehearse_ignored_files=[])
        res, lines = self._doctor()
        self._check_run(res, lines, [])

    def test_patterns_path_and_name(self):
        self.config(rehearse_ignored_files=["web/*.local"])    # with `/`: against the relative path
        res, lines = self._doctor()
        self._check_run(res, lines, [self.WEB])
        self.config(rehearse_ignored_files=[".env"])           # without `/`: against the name
        res, lines = self._doctor()
        self._check_run(res, lines, [".env"])

    # ------------------------------------------------------------ item 1

    def test_config_check(self):
        from core import config as cfgmod
        self.assertTrue("rehearse_ignored_files" in cfgmod.DEFAULTS, "devloop.rehearse_ignored_files is a known key")
        self.assertEqual(cfgmod.DEFAULTS["rehearse_ignored_files"], [".env*"])
        for good in ([], [".env*"], ["web/*.local", "*.pem"]):
            self.config(rehearse_ignored_files=good)
            cfgmod.Config(self.proj)
        for bad in ("x", None, 5, True, {}, {".env*": 1}, [""], [3], [None], [[".env*"]], [".env*", ""]):
            self.config(rehearse_ignored_files=bad)
            with self.assertRaises(osx.OSFailure, msg=json.dumps(bad)) as cm:
                cfgmod.Config(self.proj)
            self.assertIn("devloop.rehearse_ignored_files", str(cm.exception), json.dumps(bad))

    def test_config_check_cli(self):
        self.config(rehearse_ignored_files=["web/*.local"])
        res, lines = self._doctor()
        self.assertEqual(self._rows(lines), [self._row(self.WEB)], "anchor: a valid list is used (rc %d)"
                         % res.returncode)
        self.config(rehearse_ignored_files="x")
        res, lines = self._doctor()
        self.assertEqual(res.returncode, 2)
        self.assertTrue(any("devloop.rehearse_ignored_files" in l for l in (res.stdout + res.stderr).splitlines()),
                        "a line names devloop.rehearse_ignored_files")

    # ------------------------------------------------------------ item 4

    def test_readme(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        title = "## Rehearsal (`actl doctor --rehearse`)"
        self.assertIn(title, text)
        section = text.split(title, 1)[1].split("\n## ", 1)[0]
        paras = [p for p in section.split("\n\n") if "rehearse_ignored_files" in p]
        self.assertTrue(paras, "a paragraph of the Rehearsal section names devloop.rehearse_ignored_files")
        para = " ".join(paras[0].split())
        self.assertIn('".env*"', para, "the default")
        self.assertIn("is gitignored and in the main checkout but not in devloop's worktrees", para, "the row")
        bullets = [l for l in text.splitlines() if l.startswith("- ")]
        names = [b for b in bullets if b.startswith(("- Long waits:", "- Gitignored env files:",
                                                      "- Leftover worktree folders:"))]
        self.assertEqual([n.split(":")[0] for n in names],
                         ["- Long waits", "- Gitignored env files", "- Leftover worktree folders"])
        a = bullets.index(names[0])
        self.assertEqual(bullets[a + 1], names[1], "the bullet right after Long waits")
        self.assertEqual(bullets[a + 2], names[2], "Leftover worktree folders right after the bullet")
        bullet = " ".join(text.split("\n- Gitignored env files:", 1)[1].split("\n- ", 1)[0].split())
        self.assertIn("devloop.worktree_setup", bullet)
        self.assertIn("devloop.rehearse_ignored_files", bullet)


class T218Acceptance(LoopCase):
    """The two-worktree step: each layer run in <worktrees>/rehearse and <worktrees>/rehearse-2 at once."""

    # LOCK: a folder outside the worktree that both runs use; None = the run does not use it.
    # FAIL_ALONE: the run always fails. Each run appends start/end lines to RUNLOG.
    RUN_PY = r'''import json, os, sys, time
ids = sys.argv[1:]
LOCK, RUNLOG, FAIL_ALONE = %r, %r, %r
cwd = os.path.realpath(os.getcwd())
def log(what):
    with open(RUNLOG, "a") as fh:
        fh.write(json.dumps({"what": what, "t": time.time(), "cwd": cwd, "home": os.environ.get("HOME", "")}) + "\n")
def finish(status, msg):
    log("end")
    rows = [dict({"id": i, "status": status}, **({"message": msg} if msg else {})) for i in ids]
    json.dump({"schema": 1, "ids": rows, "environment_suspect": []},
              open(os.path.join(os.environ["AC_TEST_OUT"], "result.json"), "w"))
    sys.exit(0 if status == "pass" else 1)
log("start")
if FAIL_ALONE:
    finish("fail", "fails alone")
if not os.path.exists(".setup-ran"):
    finish("fail", "devloop.worktree_setup did not run here")
if LOCK:
    try:
        os.mkdir(LOCK)
    except FileExistsError:
        finish("fail", "shared-lock is held by another run")
time.sleep(3)
if LOCK:
    os.rmdir(LOCK)
finish("pass", None)
'''
    FAILED = ("two worktrees at once: failed: a layer that passes alone failed while another worktree ran it "
              "(fixed ports, or a file outside the worktree that both use)")
    NOT = "two worktrees at once: not rehearsed (%s)"

    def setUp(self):
        super().setUp()
        self.scripts = os.path.join(self.tmp, "t218-scripts")
        os.makedirs(self.scripts)
        self.run_log = os.path.join(self.tmp, "t218-runs.log")
        self.lock = os.path.join(self.tmp, "shared-lock")
        self.config(rehearse_ids={"unit": "t_ok"}, agents={r: AGENT for r in ROLES},
                    worktree_setup="echo yes > .setup-ran")
        self._tests(lock=True)
        wt = os.path.join(self.tmp, "wt")
        self.tree1 = os.path.join(wt, "rehearse")
        self.tree2 = os.path.join(wt, "rehearse-2")

    # ------------------------------------------------------------ helpers

    def _tests(self, lock, fail_alone=False):
        run_script = os.path.join(self.scripts, "run.py")
        with open(run_script, "w") as fh:
            fh.write(self.RUN_PY % (self.lock if lock else None, self.run_log, fail_alone))
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["tests"] = {"preflight": "python3 -c pass", "run": "python3 %s" % run_script}
        with open(path, "w") as fh:
            json.dump(cfg, fh)

    def _doctor(self):
        cmd = ["python3", os.path.join(LOOP, "doctor.py"), "--rehearse"]
        res = subprocess.run(cmd, cwd=self.proj, env=self.env, capture_output=True, text=True, timeout=300)
        return res, res.stdout.splitlines()

    def _runs(self):
        """[(start, end, cwd, home)] per run, in start order."""
        if not os.path.exists(self.run_log):
            return []
        with open(self.run_log) as fh:
            rows = [json.loads(l) for l in fh if l.strip()]
        open_runs, out = {}, []
        for r in rows:          # runs in one cwd never overlap except across the two trees
            if r["what"] == "start":
                open_runs.setdefault(r["cwd"], []).append(r)
            else:
                s = open_runs[r["cwd"]].pop(0)
                out.append((s["t"], r["t"], r["cwd"], s["home"]))
        return sorted(out)

    def _same(self, a, b):
        return os.path.realpath(a) == os.path.realpath(b)

    def _check_pair_ran(self, lines):
        """The step's two runs: one in each tree, overlapping, with the plain environment's HOME."""
        runs = self._runs()
        in1 = [r for r in runs if self._same(r[2], self.tree1)]
        in2 = [r for r in runs if self._same(r[2], self.tree2)]
        self.assertEqual(len(in2), 1, "one run in <worktrees>/rehearse-2 (%d runs logged)" % len(runs))
        self.assertGreaterEqual(len(in1), 2, "the plain run and the step's run in <worktrees>/rehearse")
        a, b = in1[-1], in2[0]
        self.assertTrue(a[0] < b[1] and b[0] < a[1], "the two runs overlapped in time")
        plain = [l for l in lines if l.startswith("environment plain (HOME=")]
        self.assertEqual(len(plain), 1)
        home = plain[0].split("(HOME=", 1)[1].split("): ", 1)[0]
        self.assertTrue(a[3] == home and b[3] == home, "both runs see the plain environment's HOME")

    def _check_after_envs(self, lines, line):
        k = lines.index(line)
        envs = [i for i, l in enumerate(lines) if l.startswith("environment ")]
        self.assertTrue(envs and envs[-1] < k < len(lines) - 1,
                        "the step's line is after the environments and before the last line")

    def _check_removed(self):
        self.assertFalse(os.path.exists(self.tree1), "<worktrees>/rehearse is removed")
        self.assertFalse(os.path.exists(self.tree2), "<worktrees>/rehearse-2 is removed")
        self.assertNotIn("rehearse-2", git(self.proj, "worktree", "list"))

    # ------------------------------------------------------------ items 1-4

    def test_shared_file_fails_together(self):
        self.config(machine_slots=None)
        res, lines = self._doctor()
        self.assertIn(self.FAILED, lines, "the failed line (rc %d)" % res.returncode)
        self._check_after_envs(lines, self.FAILED)
        self.assertIn("environment plain (HOME=%s): ok" % self.env.get("HOME", ""), lines, "alone it passes")
        k = lines.index(self.FAILED)
        rows = [l for l in lines if l.startswith("  run unit (t_ok) in ")]
        self.assertEqual(len(rows), 1, "exactly one failed run line")
        self.assertEqual(lines[k + 1], rows[0], "the run line follows the failed line")
        row = rows[0][len("  run unit (t_ok) in "):]
        path, rest = row.split(": ", 1)
        self.assertTrue(self._same(path, self.tree1) or self._same(path, self.tree2) or
                        path in (self.tree1, self.tree2), "names one of the two worktrees: %s" % path)
        self.assertTrue(rest.endswith(")") and " (log " in rest, "ends with (log <dir>)")
        self.assertTrue(os.path.isdir(rest.rsplit(" (log ", 1)[1][:-1]), "the log folder exists")
        self.assertTrue(lines[-1].startswith("actl doctor --rehearse: "), lines[-1])
        self.assertTrue(lines[-1].endswith("environments passed; two worktrees at once failed"), lines[-1])
        self.assertEqual(res.returncode, 1)
        self._check_pair_ran(lines)
        self._check_removed()

    def test_no_shared_file_ok(self):
        self.config(machine_slots=2)
        self._tests(lock=False)
        res, lines = self._doctor()
        self.assertIn("two worktrees at once: ok", lines, "the ok line (rc %d)" % res.returncode)
        self._check_after_envs(lines, "two worktrees at once: ok")
        self.assertEqual(lines[-1], "actl doctor --rehearse: 1 environments passed")
        self.assertEqual(res.returncode, 0)
        self._check_pair_ran(lines)       # setup ran in rehearse-2 too: the run checks its file
        self._check_removed()

    def test_one_slot_not_rehearsed(self):
        self.config(machine_slots=1)
        res, lines = self._doctor()
        line = self.NOT % "devloop.machine_slots is 1, so devloop never runs two test runs at once"
        self.assertIn(line, lines, "the not-rehearsed line (rc %d)" % res.returncode)
        self._check_after_envs(lines, line)
        self.assertEqual(res.returncode, 0)
        self.assertEqual([r for r in self._runs() if self._same(r[2], self.tree2)], [], "no run in rehearse-2")
        self._check_removed()

    def test_failed_alone_not_rehearsed(self):
        self._tests(lock=False, fail_alone=True)
        res, lines = self._doctor()
        line = self.NOT % "a layer failed alone"
        self.assertIn(line, lines, "the not-rehearsed line (rc %d)" % res.returncode)
        self._check_after_envs(lines, line)
        self.assertEqual(res.returncode, 1, "the environment failed")
        self._check_removed()

    def test_no_layer_not_rehearsed(self):
        self.config(rehearse_ids=None, base_tests=None)
        res, lines = self._doctor()
        line = self.NOT % "no layer to run"
        self.assertIn(line, lines, "the not-rehearsed line (rc %d)" % res.returncode)
        self._check_after_envs(lines, line)
        self._check_removed()

    # ------------------------------------------------------------ item 5

    def test_readme(self):
        with open(os.path.join(LOOP, "README.md")) as fh:
            text = fh.read()
        title = "## Rehearsal (`actl doctor --rehearse`)"
        self.assertIn(title, text)
        section = text.split(title, 1)[1].split("\n## ", 1)[0]
        paras = [" ".join(p.split()) for p in section.split("\n\n") if "two worktrees at once" in p]
        self.assertTrue(paras, "a paragraph of the Rehearsal section on the two-worktree step")
        self.assertIn("rehearse-2", paras[0])
        self.assertIn("devloop.machine_slots", paras[0], "when it runs")
        bullets = [l for l in text.splitlines() if l.startswith("- ")]
        names = [b for b in bullets if b.startswith(("- Holding releases:", "- Fixed ports:",
                                                      "- Unmeasured red checks:"))]
        self.assertEqual([n.split(":")[0] for n in names],
                         ["- Holding releases", "- Fixed ports", "- Unmeasured red checks"])
        a = bullets.index(names[0])
        self.assertEqual(bullets[a + 1], names[1], "Fixed ports right after Holding releases")
        self.assertEqual(bullets[a + 2], names[2], "Unmeasured red checks right after Fixed ports")
        bullet = " ".join(text.split("\n- Fixed ports:", 1)[1].split("\n- ", 1)[0].split())
        self.assertIn("devloop.machine_slots", bullet)
        self.assertIn("actl doctor --rehearse", bullet)


if __name__ == "__main__":
    unittest.main()
