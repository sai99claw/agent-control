"""rehearse: `actl doctor --rehearse` runs preflight and one test run per layer in a fresh worktree
under each agent environment (plain, and each account an adapter command selects)."""

import fcntl
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, HOME, LOOP, ROLES, LoopCase, git  # noqa: E402,F401
from core import osx, rehearse  # noqa: E402
from core.config import Config  # noqa: E402


class T216Acceptance(LoopCase):

    RUN_PY = r'''import json, os, sys
ids = sys.argv[1:]   # testiface: sh -c '<cmd> "$@"' ac-test <ids>
json.dump({"schema": 1, "ids": [{"id": i, "status": "pass"} for i in ids], "environment_suspect": []},
          open(os.path.join(os.environ["KEEPDAG_TEST_OUT"], "result.json"), "w"))
sys.exit(0)
'''

    PREFLIGHT_PY = r'''import os, sys
home = os.environ.get("HOME", "").rstrip("/")
sys.exit(1 if home.endswith("/agy/a1") and FAIL_AGY else 0)
'''

    TRIP = '#!/bin/sh\necho "$0 $*" >> %s\nexit 97\n'

    def setUp(self):
        super().setUp()
        self.reg = self.env["KEEPDAG_ACCOUNTS_DIR"]
        self.agy_dir = os.path.join(self.reg, "agy", "a1")
        os.makedirs(self.agy_dir)
        self._account({"cli": "agy", "kind": "login", "model": "m"})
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
        self._account({"cli": "agy", "kind": "login", "model": "m", "enabled": False})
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

class T217Acceptance(LoopCase):
    """Gitignored files (.env* by default) in the main checkout that the rehearsal worktree lacks."""

    RUN_PY = r'''import json, os, sys
ids = sys.argv[1:]
json.dump({"schema": 1, "ids": [{"id": i, "status": "pass"} for i in ids], "environment_suspect": []},
          open(os.path.join(os.environ["KEEPDAG_TEST_OUT"], "result.json"), "w"))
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
        self.config(worktree_setup='mkdir -p web && cp "$KEEPDAG_ROOT/web/.env.development.local" web/')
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
              open(os.path.join(os.environ["KEEPDAG_TEST_OUT"], "result.json"), "w"))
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


ADAPTERS = os.path.join(LOOP, "adapters")

# A test command that records what it saw (one JSON line per call), then passes every asked id.
SEEN = r'''
import fcntl, json, os, sys
cmd, ids = sys.argv[1], sys.argv[2:]
slot, held = os.environ.get("DEVLOOP_SLOT"), None
if slot:
    fd = os.open(slot, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = False
    except OSError:
        held = True
with open(os.environ["SEEN_FILE"], "a") as fh:
    fh.write(json.dumps({"cmd": cmd, "ids": ids, "home": os.environ.get("HOME"), "slot": slot,
                         "held": held, "path": os.environ.get("PATH"), "cwd": os.getcwd(),
                         "code_root": os.environ.get("KEEPDAG_CODE_ROOT"),
                         "claude_dir": os.environ.get("CLAUDE_CONFIG_DIR")}) + "\n")
if cmd == "run":
    json.dump({"schema": 1, "environment_suspect": [], "ids": [{"id": i, "status": "pass"} for i in ids]},
              open(os.path.join(os.environ["KEEPDAG_TEST_OUT"], "result.json"), "w"))
'''


class RehearseUnits(LoopCase):
    def setUp(self):
        super().setUp()
        self.reg = os.environ["KEEPDAG_ACCOUNTS_DIR"]
        self.seen = os.path.join(self.tmp, "seen.jsonl")
        self.env["SEEN_FILE"] = self.seen
        script = os.path.join(self.tmp, "seen.py")
        with open(script, "w") as fh:
            fh.write(SEEN)
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            conf = json.load(fh)
        conf["tests"] = {"preflight": "python3 %s preflight" % script, "run": "python3 %s run" % script}
        with open(path, "w") as fh:
            json.dump(conf, fh)
        # tripwires: a real CLI started by anything here leaves a line
        self.trip = os.path.join(self.tmp, "trip.txt")
        trip_bin = os.path.join(self.tmp, "trip-bin")
        os.makedirs(trip_bin)
        for cli in ("agy", "claude", "codex"):
            with open(os.path.join(trip_bin, cli), "w") as fh:
                fh.write("#!/bin/sh\necho %s >> %s\n" % (cli, self.trip))
            os.chmod(os.path.join(trip_bin, cli), 0o755)
        self.env["PATH"] = trip_bin + os.pathsep + self.env["PATH"]

    def account(self, aid, **extra):
        folder = os.path.join(self.reg, aid)
        os.makedirs(folder)
        with open(os.path.join(folder, "account.json"), "w") as fh:
            json.dump(dict({"cli": aid.split("/")[0], "kind": "login", "model": "m"}, **extra), fh)
        return folder

    def doctor(self):
        return subprocess.run(["python3", os.path.join(LOOP, "doctor.py"), "--rehearse"], cwd=self.proj,
                              env=self.env, capture_output=True, text=True, timeout=240)

    def calls(self):
        if not os.path.exists(self.seen):
            return []
        with open(self.seen) as fh:
            return [json.loads(line) for line in fh]

    # ------------------------------------------------------------ the environment list

    def test_plain_first_then_accounts_in_order_of_first_appearance(self):
        self.account("agy/a1")
        self.account("claude/c1")
        c1 = [os.path.join(ADAPTERS, "claude"), "--account", "claude/c1", "-p", "--model", "m"]
        self.config(agents=dict({r: AGENT for r in ROLES}, worker=[c1, {"accounts": ["agy/*"]}],
                                creator={"accounts": ["agy/*"]}, reviewer={"accounts": ["nothing/*"]}))
        envs = rehearse.environments(Config(self.proj))
        self.assertEqual([n for n, _ in envs], ["plain", "agy/a1", "claude/c1"])
        self.assertIsNone(envs[0][1])
        self.assertEqual(envs[2][1], c1)

    def test_no_plain_when_every_command_is_an_adapter_command(self):
        self.account("codex/x")
        self.config(agents={r: {"accounts": ["codex/*"]} for r in ROLES})
        self.assertEqual([n for n, _ in rehearse.environments(Config(self.proj))], ["codex/x"])

    # ------------------------------------------------------------ the plan

    def test_steps_follow_rehearse_ids_in_order(self):
        self.config(rehearse_ids={"unit": "t_a", "browser": "browser:chromium:t_b"})
        self.assertEqual(rehearse.steps(Config(self.proj)), [
            ("preflight", "preflight", [], "preflight"),
            ("run unit (t_a)", "run", ["t_a"], "run-1"),
            ("run browser (browser:chromium:t_b)", "run", ["browser:chromium:t_b"], "run-2")])

    def test_null_rehearse_ids_is_one_base_layer_or_nothing(self):
        self.config(base_tests=["t_x", "t_y"])
        self.assertEqual(rehearse.layers(Config(self.proj)), [("base", ["t_x", "t_y"])])
        self.config(base_tests=None)
        self.assertEqual(rehearse.layers(Config(self.proj)), [])
        self.assertEqual(rehearse.steps(Config(self.proj)), [("preflight", "preflight", [], "preflight")])

    # ------------------------------------------------------------ the stand-in

    def test_without_folder_drops_only_that_folder(self):
        bin_dir = os.path.join(self.tmp, "b")
        os.makedirs(bin_dir)
        link = os.path.join(self.tmp, "link")
        os.symlink(bin_dir, link)
        path = os.pathsep.join([bin_dir, "/usr/bin", link, bin_dir + "/", "/bin"])
        self.assertEqual(rehearse.without_folder(path, bin_dir), os.pathsep.join(["/usr/bin", "/bin"]))

    def test_stand_in_programs_exec_the_stand_in(self):
        folder = rehearse.write_stand_ins(os.path.join(self.tmp, "stand"))
        for cli in ("agy", "claude", "codex"):
            path = os.path.join(folder, cli)
            self.assertTrue(os.access(path, os.X_OK))
            with open(path) as fh:
                self.assertIn(rehearse.STAND_IN, fh.read())

    def test_claude_account_runs_with_the_adapters_environment(self):
        folder = self.account("claude/c1")
        self.config(agents={r: {"accounts": ["claude/*"]} for r in ROLES}, rehearse_ids={"unit": "t_ok"})
        res = self.doctor()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("environment claude/c1 (HOME=", res.stdout)
        self.assertNotIn("environment plain", res.stdout)
        calls, pair = self.calls()[:2], self.calls()[2:]
        self.assertEqual([c["cmd"] for c in calls], ["preflight", "run"])
        stand_bin = os.path.join(self.tmp, "wt", "runs", "rehearse", "bin")
        for c in calls:
            self.assertEqual(c["claude_dir"], folder)
            self.assertNotIn(stand_bin, c["path"].split(os.pathsep))
            self.assertEqual(c["code_root"], os.path.join(self.tmp, "wt", "rehearse"))
        # #218: then the layer in two worktrees at once, with the plain environment
        self.assertEqual(sorted((c["cmd"], c["code_root"], c["claude_dir"]) for c in pair),
                         [("run", os.path.join(self.tmp, "wt", n), None) for n in ("rehearse", "rehearse-2")])
        self.assertFalse(os.path.exists(self.trip))

    # ------------------------------------------------------------ item 8: slot, pool, logs

    def test_holds_a_test_run_and_passes_its_slot_writes_nothing_into_the_pool(self):
        self.account("agy/a1")
        self.config(machine_slots=1, rehearse_ids={"unit": "t_ok"},
                    agents=dict({r: AGENT for r in ROLES}, verifier={"accounts": ["agy/*"]}))
        pool_head = git(self.pool_path, "rev-parse", "HEAD")
        res = self.doctor()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(res.stdout.rstrip().endswith("actl doctor --rehearse: 2 environments passed"),
                        res.stdout)
        slot = os.path.join(os.environ["KEEPDAG_MACHINE_DIR"], "slots", "slot-0")
        calls = self.calls()
        self.assertEqual(len(calls), 4)
        for c in calls:
            self.assertEqual((c["slot"], c["held"]), (slot, True), c)
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), pool_head)
        self.assertFalse(self.snap().tickets)
        logs = os.path.join(self.tmp, "wt", "runs", "rehearse")
        for sub in ("plain/preflight", "plain/run-1", "agy/a1/preflight", "agy/a1/run-1",
                    "agy/a1/adapter.log"):
            self.assertTrue(os.path.exists(os.path.join(logs, sub)), sub)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "rehearse")))
        self.assertFalse(os.path.exists(self.trip))

    def test_no_main_branch_cannot_start(self):
        self.config(main_branch="nope")
        res = self.doctor()
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip().splitlines()[-1],
                         "actl doctor --rehearse: cannot start: no main branch nope in %s "
                         "(devloop.main_branch)" % self.proj)

    def test_slot_is_given_back_and_environ_restored_in_process(self):
        self.config(machine_slots=1)
        with mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj}), \
                mock.patch("sys.stdout"), \
                mock.patch.object(rehearse, "environments", return_value=[]):
            os.environ.pop("DEVLOOP_SLOT", None)
            self.assertEqual(rehearse.main(self.proj), 0)
            self.assertNotIn("DEVLOOP_SLOT", os.environ)
        fd = os.open(os.path.join(os.environ["KEEPDAG_MACHINE_DIR"], "slots", "slot-0"), os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # free again
        finally:
            os.close(fd)


# #218: a run that passes only when the run of the other worktree is under way at the same time
# (each leaves its own marker and waits for the other's), or, with RACE_DIR set, one that fails
# when another run holds the shared folder.
PAIR_RUN = r'''
import json, os, sys, time
ids, me = sys.argv[1:], os.path.basename(os.environ["KEEPDAG_CODE_ROOT"])
ok = True
race = os.environ.get("RACE_DIR")
if race:
    try:
        os.mkdir(race)
        time.sleep(2)
        os.rmdir(race)
    except FileExistsError:
        ok = False
else:
    marks = os.environ["MARK_DIR"]
    open(os.path.join(marks, me), "w").close()
    end = time.time() + 20
    while len(os.listdir(marks)) < 2 and time.time() < end:
        time.sleep(0.05)
    ok = len(os.listdir(marks)) == 2
json.dump({"schema": 1, "environment_suspect": [],
           "ids": [{"id": i, "status": "pass" if ok else "fail"} for i in ids]},
          open(os.path.join(os.environ["KEEPDAG_TEST_OUT"], "result.json"), "w"))
sys.exit(0 if ok else 1)
'''


class PairUnits(LoopCase):
    """#218: run_pair's runs."""

    def setUp(self):
        super().setUp()
        script = os.path.join(self.tmp, "pair_run.py")
        with open(script, "w") as fh:
            fh.write(PAIR_RUN)
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            conf = json.load(fh)
        conf["tests"] = {"preflight": "python3 -c pass", "run": "python3 %s" % script}
        with open(path, "w") as fh:
            json.dump(conf, fh)
        self.config(rehearse_ids={"unit": "t_ok", "web": "t_web"})

    def trees(self):
        out = []
        for name in ("rehearse", "rehearse-2"):
            out.append(os.path.join(self.tmp, "wt", name))
            os.makedirs(out[-1])
        return out

    def test_runs_of_a_layer_overlap(self):
        marks = os.path.join(self.tmp, "marks")
        trees, cfg = self.trees(), Config(self.proj)
        for layer in ("unit", "web"):
            os.makedirs(marks)
            with mock.patch.dict(os.environ, {"MARK_DIR": marks}):
                cfg.values["rehearse_ids"] = {layer: "t_" + layer}
                self.assertEqual(rehearse.run_pair(cfg, trees, os.path.join(self.tmp, "pair")), [])
            self.assertEqual(sorted(os.listdir(marks)), ["rehearse", "rehearse-2"])
            for name in os.listdir(marks):
                os.remove(os.path.join(marks, name))
            os.rmdir(marks)

    def test_a_run_that_collides_gives_one_line(self):
        trees, cfg = self.trees(), Config(self.proj)
        folder = os.path.join(self.tmp, "pair")
        with mock.patch.dict(os.environ, {"RACE_DIR": os.path.join(self.tmp, "shared")}):
            lines = rehearse.run_pair(cfg, trees, folder)
        self.assertEqual(len(lines), 2, lines)    # one per layer
        for line, (layer, tid), log in zip(lines, (("unit", "t_ok"), ("web", "t_web")), ("run-1", "run-2")):
            tree = [t for t in trees if (" in %s: " % t) in line]
            self.assertEqual(len(tree), 1, line)
            self.assertEqual(line, "  run %s (%s) in %s: 1 failing: (log %s)"
                             % (layer, tid, tree[0], os.path.join(folder, os.path.basename(tree[0]), log)))


if __name__ == "__main__":
    unittest.main()
