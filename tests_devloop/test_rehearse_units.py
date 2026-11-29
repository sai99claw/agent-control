"""Units of `actl doctor --rehearse` (devloop/core/rehearse.py, devloop/rehearse_cli.py, #216)."""

import fcntl
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, LOOP, ROLES, LoopCase, git  # noqa: E402
from core import osx, rehearse  # noqa: E402
from core.config import Config  # noqa: E402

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
                         "code_root": os.environ.get("AC_CODE_ROOT"),
                         "claude_dir": os.environ.get("CLAUDE_CONFIG_DIR")}) + "\n")
if cmd == "run":
    json.dump({"schema": 1, "environment_suspect": [], "ids": [{"id": i, "status": "pass"} for i in ids]},
              open(os.path.join(os.environ["AC_TEST_OUT"], "result.json"), "w"))
'''


class RehearseUnits(LoopCase):
    def setUp(self):
        super().setUp()
        self.reg = os.environ["AC_ACCOUNTS_DIR"]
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
            json.dump(dict({"cli": aid.split("/")[0], "kind": "login"}, **extra), fh)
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
        c1 = [os.path.join(ADAPTERS, "claude"), "--account", "claude/c1", "-p"]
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

    def test_rehearse_ids_check(self):
        for bad in (5, {}, [], "t", {"unit": ""}, {"": "t"}, {"unit": ["t"]}):
            self.config(rehearse_ids=bad)
            with self.assertRaises(osx.OSFailure) as got:
                Config(self.proj)
            self.assertIn("devloop.rehearse_ids", str(got.exception))
        self.config(rehearse_ids={"unit": "t"})
        self.assertEqual(Config(self.proj).rehearse_ids, {"unit": "t"})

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
        calls = self.calls()
        self.assertEqual([c["cmd"] for c in calls], ["preflight", "run"])
        stand_bin = os.path.join(self.tmp, "wt", "runs", "rehearse", "bin")
        for c in calls:
            self.assertEqual(c["claude_dir"], folder)
            self.assertNotIn(stand_bin, c["path"].split(os.pathsep))
            self.assertEqual(c["code_root"], os.path.join(self.tmp, "wt", "rehearse"))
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
        slot = os.path.join(self.tmp, "wt", "slots", "slot-0")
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
        with mock.patch.dict(os.environ, {"AC_ROOT": self.proj}), \
                mock.patch("sys.stdout"), \
                mock.patch.object(rehearse, "environments", return_value=[]):
            os.environ.pop("DEVLOOP_SLOT", None)
            self.assertEqual(rehearse.main(self.proj), 0)
            self.assertNotIn("DEVLOOP_SLOT", os.environ)
        fd = os.open(os.path.join(self.tmp, "wt", "slots", "slot-0"), os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # free again
        finally:
            os.close(fd)


if __name__ == "__main__":
    unittest.main()


class IgnoredFileUnits(LoopCase):
    """#217: the matching rule of rehearse.missing_ignored."""

    def listed(self, patterns, files, in_tree=()):
        git(self.proj, "init", "-q") if not os.path.isdir(os.path.join(self.proj, ".git")) else None
        with open(os.path.join(self.proj, ".gitignore"), "w") as fh:
            fh.write(".env*\nnode_modules/\n*.local\n")
        tree = os.path.join(self.tmp, "tree")
        os.makedirs(tree, exist_ok=True)
        for base, names in ((self.proj, files), (tree, in_tree)):
            for name in names:
                path = os.path.join(base, name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "w").close()
        cfg = Config(self.proj)
        cfg.values["rehearse_ignored_files"] = patterns
        return rehearse.missing_ignored(cfg, rehearse.Git(self.proj), tree)

    def test_name_pattern_matches_in_any_folder_and_skips_ignored_folders(self):
        got = self.listed([".env*"], [".env", "web/.env.local", "node_modules/x/.env", "a.local"])
        self.assertEqual(got, [".env", "web/.env.local"])

    def test_slash_pattern_matches_the_relative_path(self):
        got = self.listed(["web/*.local"], [".env", "web/a.local", "b.local"])
        self.assertEqual(got, ["web/a.local"])

    def test_file_in_worktree_and_empty_list_give_nothing(self):
        self.assertEqual(self.listed([".env*"], [".env", "web/.env.x"], in_tree=[".env", "web/.env.x"]), [])
        self.assertEqual(self.listed([], [".env"]), [])

    def test_rows_have_the_ticket_form(self):
        self.assertEqual(rehearse.ignored_rows(["a/.env"]), [(
            "warning", "a/.env is gitignored and in the main checkout but not in devloop's worktrees after "
            "devloop.worktree_setup: builds and tests in agent worktrees run without it",
            "copy it in devloop.worktree_setup, or commit a default the tests can use")])

    def test_bad_config_value_is_refused(self):
        for bad in ("x", [""], [1]):
            path = os.path.join(self.proj, "board", "config.json")
            with open(path) as fh:
                conf = json.load(fh)
            conf.setdefault("devloop", {})["rehearse_ignored_files"] = bad
            with open(path, "w") as fh:
                json.dump(conf, fh)
            with self.assertRaises(osx.OSFailure) as ctx:
                Config(self.proj)
            self.assertIn("devloop.rehearse_ignored_files", str(ctx.exception))
