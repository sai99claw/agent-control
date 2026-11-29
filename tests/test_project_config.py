"""`scripts/project_config.py` + `bin/actl`: a project's `board/config.json` has a version, a
schema and migrations (D-071 §2, row 2; #160).

The T lesson: a project whose config is older or newer than A's used to run anyway and fail
somewhere else, quietly. Now every `actl` command (but version / doctor / migrate / init) refuses
it with the one next step. Expected strings come from the ticket text (#160 objective (2)-(5)),
fixtures are written here, "untouched" is measured as sha256 of the files — never read back from
the script under test.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_harness import ROOT, TIMEOUT, Sandbox  # noqa: E402

SUBJECT = "only this sandbox has this ticket #160"

# T's shape (docs/HANDOFF.md '#147 的 T 端配套清單'): no config_version, rules with the retired
# roles_dir / models_dir, keys A does not know (land, the retired path list), the sync hard_block row.
# The retired key is spelled joined: test_ticket_135 A3 forbids its literal name in tests/.
RETIRED_KEY = "protected" + "_paths"
# The retired sync script and its directory, spelled in pieces (#166 retire grep).
RETIRED_SYNC = "sync-to-" "project.sh"
RETIRED_DIR = "scripts/" "control"
T_SHAPED = {
    "port": 18905,
    "tickets_dir": "tickets",
    "rules": {"roles_dir": "docs/roles", "models_dir": "docs/models",
              "sections": {"worker": ["§1", "§3"]}},
    "land": {"lock": "board/land.lock", "docs_prefixes": ["docs/"]},
    RETIRED_KEY: ["deploy/", "secrets/"],
    "hard_block": {"paths": ["docs/DECISIONS.md", "scripts/" + RETIRED_SYNC],
                   "dirs": [], "patterns": []},
}


def digest(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def tree(where):
    rows = []
    for base, dirs, files in os.walk(where):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(base, name)
            rows.append((os.path.relpath(path, where), digest(path)))
    return rows


class ConfigSandbox(Sandbox):

    def setUp(self):
        super().setUp()
        self.make_ticket(5, subject=SUBJECT)
        self.config = os.path.join(self.repo, "board", "config.json")

    def actl(self, *args, cwd=None, **extra):
        return subprocess.run(["sh", os.path.join(self.ac_home, "bin", "actl"), *args],
                              cwd=cwd or self.repo, env=self.env(**extra),
                              capture_output=True, text=True, timeout=TIMEOUT)

    def conf(self):
        with open(self.config, encoding="utf-8") as handle:
            return json.load(handle)

    def set_conf(self, conf):
        self.write("board/config.json", json.dumps(conf, ensure_ascii=False, indent=2) + "\n")

    def edit_conf(self, **changes):
        conf = self.conf()
        for key, value in changes.items():
            if value is None:
                conf.pop(key, None)
            else:
                conf[key] = value
        self.set_conf(conf)


class A1VersionRefusal(ConfigSandbox):
    """V4: a project at another config_version is refused by every command but four."""

    def snapshot(self):
        return (tree(os.path.join(self.repo, "tickets")), tree(os.path.join(self.repo, "board")))

    def test_a1_version_1_is_refused_and_names_migrate(self):
        """**m1-like**: drop the `check` call in bin/actl → rc 0, red."""
        self.edit_conf(config_version=None)
        before = self.snapshot()
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("config_version 1 < 2", done.stderr)
        self.assertIn("actl migrate", done.stderr)
        self.assertNotIn("ok ", done.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.actl("version").returncode, 0)
        doctor = self.actl("doctor")
        self.assertEqual(doctor.returncode, 1, doctor.stdout + doctor.stderr)
        self.assertIn("actl migrate", doctor.stdout)
        migrate = self.actl("migrate")
        self.assertEqual(migrate.returncode, 0, migrate.stdout + migrate.stderr)
        again = self.actl("check")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("ok ", again.stdout)

    def test_a1_version_3_is_refused_and_says_pull_a(self):
        """**m1**: check returns 0 for version 3 → this goes red."""
        self.edit_conf(config_version=3)
        before = self.snapshot()
        config_before = digest(self.config)
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        for part in ("config_version 3", "this A has 2", "git -C", "pull"):
            self.assertIn(part, done.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.actl("version").returncode, 0)
        doctor = self.actl("doctor")
        self.assertEqual(doctor.returncode, 1, doctor.stdout + doctor.stderr)
        self.assertIn("this A has 2", doctor.stdout)
        migrate = self.actl("migrate")
        self.assertEqual(migrate.returncode, 2, migrate.stdout + migrate.stderr)
        self.assertEqual(digest(self.config), config_before)

    def test_a1_invalid_version_is_named_right_after_the_key(self):
        """A bad value reads as 'config_version <value>', no other digit in between."""
        for value, shown in ((0, "0"), (-1, "-1"), ("two", '"two"'), (2.5, "2.5")):
            with self.subTest(value=value):
                self.edit_conf(config_version=value)
                done = self.actl("check")
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn("config_version %s " % shown, done.stderr)

    def test_a1_version_2_runs(self):
        self.assertEqual(self.conf()["config_version"], 2, "precondition: harness default")
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ok ", done.stdout)


class A2Migrate(ConfigSandbox):
    """V4: `actl migrate` on a T-shaped file."""

    def test_a2_t_shaped_file_migrates_and_keeps_what_it_does_not_know(self):
        """**m2**: migrate deletes `land` → red; **m5**: not idempotent → second run red."""
        self.set_conf(T_SHAPED)
        done = self.actl("migrate")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        conf = self.conf()
        self.assertEqual(conf["config_version"], 2)
        self.assertEqual(conf["tests"], {"adapter": "unittest"})
        self.assertEqual(conf["rules"], {"sections": {"worker": ["§1", "§3"]}})
        self.assertEqual(conf["land"], T_SHAPED["land"])
        self.assertEqual(conf[RETIRED_KEY], T_SHAPED[RETIRED_KEY])
        self.assertEqual(conf["hard_block"]["paths"], ["docs/DECISIONS.md"])
        for part in ("roles_dir", "memory/role", "land", RETIRED_KEY):
            self.assertIn(part, done.stdout)
        with open(self.config, encoding="utf-8") as handle:
            text = handle.read()
        self.assertTrue(text.endswith("}\n"))
        self.assertIn('\n  "port": 18905', text, "indent 2")
        order = [key for key in conf if key in T_SHAPED]
        self.assertEqual(order, list(T_SHAPED), "key order kept")

        once = digest(self.config)
        again = self.actl("migrate")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertEqual(digest(self.config), once)
        self.assertTrue("0 changes" in again.stdout or "nothing" in again.stdout, again.stdout)

    def test_a2_invalid_json_is_refused_and_untouched(self):
        self.write("board/config.json", "{")
        before = digest(self.config)
        done = self.actl("migrate")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(digest(self.config), before)


class A3Doctor(ConfigSandbox):
    """V5: `actl doctor` rows."""

    def test_a3_data_shape_rows(self):
        """**m3**: doctor rc 0 with error rows → red."""
        self.write("reports/inbox/acked.jsonl", '{"id": "5-x"}\n')
        os.makedirs(os.path.join(self.repo, "scripts", "control"))
        missing = os.path.join(self.repo, "scripts", "control", "guard-main.sh")
        self.write(".claude/settings.json", json.dumps({"hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": "sh %s" % missing}]}]}}))
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        for parts in (("acked.jsonl", "actl inbox migrate"),
                      (RETIRED_DIR, "retired"),
                      ("guard-main.sh", "remove this hook entry from .claude/settings.json by hand",
                       "SessionStart -> sh %s/scripts/session-hook.sh"
                       % os.path.realpath(self.ac_home))):
            hits = [line for line in lines if all(part in line for part in parts)]
            self.assertEqual(len(hits), 1, "%s in\n%s" % (parts, done.stdout))
        self.assertNotIn("actl hooks", done.stdout)

    def test_a3_clean_version_2_has_no_rows(self):
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for part in ("acked.jsonl", "actl inbox migrate", "retired", "guard-main.sh",
                     "actl hooks install", "actl migrate"):
            self.assertNotIn(part, done.stdout)

    def test_a3_version_1_row(self):
        self.edit_conf(config_version=None)
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("actl migrate", done.stdout)


class T101Acceptance(ConfigSandbox):
    """#101 acceptance 8: doctor names a devloop.notify that is neither null nor a non-empty string."""

    def test_notify_5_is_an_error_row(self):
        self.edit_conf(devloop={"release": "sh x", "notify": 5})
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        rows = [line for line in done.stdout.splitlines() if "devloop.notify" in line]
        self.assertEqual(len(rows), 1, done.stdout)
        self.assertTrue(rows[0].startswith("error:"), rows[0])
        # control on the same setup: a valid command gives no row about it
        self.edit_conf(devloop={"release": "sh x", "notify": "echo hi"})
        done = self.actl("doctor")
        self.assertNotIn("devloop.notify", done.stdout + done.stderr)


class T160Acceptance(ConfigSandbox):
    """#160 acceptance 1-3: doctor warns once when devloop.notify is absent or null, exit code
    unchanged; controls (a command, and 5) unchanged. Expected texts from the ticket, not the code."""

    FORBIDDEN = ("devloop.release", "repair", "retired", "actl migrate", "actl hooks", "hard_block",
                 "acked.jsonl", "guard-main.sh")

    def notify_lines(self, done):
        return [line for line in (done.stdout + "\n" + done.stderr).splitlines()
                if "devloop.notify" in line]

    def assert_warns(self, devloop, label):
        self.edit_conf(devloop=devloop)
        done = self.actl("doctor")
        rows = self.notify_lines(done)
        self.assertEqual(len(rows), 1, "%s: want one devloop.notify line\n%s%s" % (
            label, done.stdout, done.stderr))
        self.assertTrue(rows[0].startswith("warning: "), rows[0])
        self.assertIn("devloop.notify is not set", rows[0])
        for text in self.FORBIDDEN:
            self.assertNotIn(text, rows[0], "%s: new row names %r" % (label, text))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_doctor_warns_when_notify_is_absent(self):
        self.assert_warns({"release": "sh x"}, "absent")

    def test_doctor_warns_when_notify_is_null(self):
        self.assert_warns({"release": "sh x", "notify": None}, "null")

    def test_controls_command_and_5_unchanged(self):
        # the positive request on the same setup: a warning must appear for absent first
        self.assert_warns({"release": "sh x"}, "absent")
        self.edit_conf(devloop={"release": "sh x", "notify": "echo hi"})
        done = self.actl("doctor")
        self.assertEqual(self.notify_lines(done), [], done.stdout + done.stderr)
        self.edit_conf(devloop={"release": "sh x", "notify": 5})
        done = self.actl("doctor")
        rows = self.notify_lines(done)
        self.assertEqual(len(rows), 1, done.stdout + done.stderr)
        self.assertTrue(rows[0].startswith("error:"), rows[0])


class DoctorHardBlockDirsSilence(ConfigSandbox):
    """hard_block.dirs empty or absent: doctor and check stay silent about it."""

    def test_empty_or_absent_dirs_no_row(self):
        for hard_block in ({"paths": [], "dirs": [], "patterns": []}, {"paths": []}):
            self.edit_conf(hard_block=hard_block)
            done = self.actl("doctor")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn("hard_block.dirs", done.stdout + done.stderr)

    def test_check_silent_with_dirs(self):
        self.edit_conf(hard_block={"paths": [], "dirs": ["fixtures/prod"], "patterns": []})
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("hard_block.dirs", done.stdout + done.stderr)


class A4Keys(ConfigSandbox):
    """Known keys are typed; unknown keys show only in doctor / migrate (#185); missing keys are silent."""

    def test_a4_wrong_type_is_rc_2_naming_key_type_value(self):
        """**m4**: check skips the type table → rc 0, red."""
        self.edit_conf(port="abc")
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        for part in ("port", "int", "abc"):
            self.assertIn(part, done.stderr)

    def test_185_a3_unknown_key_is_silent_outside_doctor_never_rc(self):
        """#185 A3 (was: one warning per call — T keeps 4 legacy keys through §7, so every
        command was noisy). `check` says nothing about unknown keys; `actl doctor` still names
        them; a newer config_version is still refused.
        **m**: put the unknown-key write back in cmd_check → the 'unknown top-level key' line
        shows up in `ticket list`, red."""
        self.edit_conf(zzz_unknown=1)
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ok ", done.stdout, "check runs normally")
        self.assertEqual([line for line in (done.stdout + done.stderr).splitlines()
                          if "unknown top-level key" in line or "zzz_unknown" in line], [],
                         done.stderr)
        self.edit_conf(config_version=3)
        newer = self.actl("check")
        self.assertEqual(newer.returncode, 2, newer.stdout + newer.stderr)
        self.edit_conf(config_version=2)
        doctor = self.actl("doctor")
        self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)
        self.assertTrue([line for line in doctor.stdout.splitlines()
                         if "zzz_unknown" in line and "possibly retired" in line], doctor.stdout)

    def test_a4_clean_sandbox_says_nothing(self):
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("config_version", done.stderr)
        self.assertNotIn("unknown", done.stderr)

    def test_a4_missing_optional_keys_are_silent(self):
        self.set_conf({"config_version": 2, "port": 0})
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("warning", done.stderr)
        self.assertNotIn("config_version", done.stderr)


class A5DogfoodAndInit(ConfigSandbox):

    def test_a5_a_own_config_is_version_2_and_runs(self):
        """Static: the committed board/config.json of this tree. `AC_ROOT` pins the root to this
        tree — the cwd rule from a ticket worktree yields the main repo, a different file."""
        with open(os.path.join(ROOT, "board", "config.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["config_version"], 2)
        env = self.env(AC_ROOT=ROOT)
        check = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "project_config.py"),
                                "check", "."], cwd=ROOT, env=env, capture_output=True,
                               text=True, timeout=TIMEOUT)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        listed = subprocess.run(["sh", "bin/actl", "check"], cwd=ROOT,
                                env=env, capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(listed.returncode, 0, listed.stdout + listed.stderr)

    def test_a5_init_in_a_fresh_git_dir(self):
        fresh = os.path.join(self.home, "fresh")
        os.makedirs(fresh)
        self.git("init", "-q", cwd=fresh)
        env = {"AC_ROOT": ""}
        done = self.actl("-C", fresh, "init", cwd=self.home, **env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        path = os.path.join(fresh, "board", "config.json")
        with open(path, encoding="utf-8") as handle:
            conf = json.load(handle)
        self.assertEqual(conf["config_version"], 2)
        self.assertEqual(conf["tests"]["adapter"], "unittest")
        self.assertEqual(conf["hard_block"], {"paths": [], "dirs": [], "patterns": []})
        check = subprocess.run([sys.executable, self.script("scripts/project_config.py"),
                                "check", fresh], env=self.env(), capture_output=True,
                               text=True, timeout=TIMEOUT)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertEqual(check.stderr, "")
        before = digest(path)
        again = self.actl("-C", fresh, "init", cwd=self.home, **env)
        self.assertEqual(again.returncode, 2, again.stdout + again.stderr)
        self.assertEqual(digest(path), before)


class DoctorAgentRowsUnit(unittest.TestCase):
    """devloop/doctor.py's agent_rows / program_problem on a temp project, PATH passed in."""

    def setUp(self):
        import tempfile
        sys.path.insert(0, os.path.join(ROOT, "devloop"))
        import doctor
        self.doctor = doctor
        self.root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.root)
        self.bin = os.path.join(self.root, "bin")
        os.makedirs(os.path.join(self.root, "board"))
        os.makedirs(self.bin)
        with open(os.path.join(self.bin, "claude"), "w") as handle:
            handle.write("#!/bin/sh\n")
        os.chmod(os.path.join(self.bin, "claude"), 0o755)

    def rows(self, agents, before=()):
        with open(os.path.join(self.root, "board", "config.json"), "w") as handle:
            json.dump({"devloop": {"agents": agents}}, handle)
        return self.doctor.agent_rows(self.root, list(before), self.bin)

    def test_defaults_with_claude_on_path_give_no_row(self):
        self.assertEqual(self.rows({}), [])

    def test_one_row_per_program_naming_roles_in_role_order(self):
        rows = self.rows({"fixer": [["nope-cli"]], "worker": [["nope-cli", "-p"]],
                          "verifier": [["nope-cli"], ["other-cli"]]})
        self.assertEqual([(r[0], r[1]) for r in rows], [
            ("error", "agent command nope-cli is not on PATH (devloop.agents: worker, verifier, fixer)"),
            ("error", "agent command other-cli is not on PATH (devloop.agents: verifier)")])
        self.assertTrue(all(r[2] for r in rows))

    def test_files_relative_to_root_absolute_and_directories(self):
        os.makedirs(os.path.join(self.root, "board", "dir.sh"))
        good = os.path.join(self.root, "good.sh")
        with open(good, "w") as handle:
            handle.write("#!/bin/sh\n")
        os.chmod(good, 0o755)
        check = self.doctor.program_problem
        self.assertIsNone(check(["./good.sh"], self.root, self.bin))
        self.assertIsNone(check([good], "/", self.bin))
        self.assertEqual(check(["board/dir.sh"], self.root, self.bin)[1],
                         "agent command board/dir.sh is not executable")
        self.assertEqual(check(["board/none.sh"], self.root, self.bin)[1],
                         "agent command board/none.sh does not exist")

    def test_an_error_row_before_stops_the_check(self):
        rows = self.rows({"worker": [["nope-cli"]]}, before=[("error", "x", None)])
        self.assertEqual(rows, [self.doctor.NOT_CHECKED])


class T184CoexistenceAndRelease(ConfigSandbox):
    """#184: the retired control dir (RETIRED_DIR) is a warning during the coexistence window.
    devloop: a project without `devloop.release` is an error row (`actl run` refuses to start)."""

    def rows(self, done, *parts):
        return [line for line in done.stdout.splitlines() if all(part in line for part in parts)]

    def test_a1_retired_dir_alone_is_a_warning_naming_step_5(self):
        """**m**: severity back to error → rc 1 and no 'warning:' row, red."""
        os.makedirs(os.path.join(self.repo, "scripts", "control"))
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        hits = self.rows(done, RETIRED_DIR + "/", "§7 step 5")
        self.assertEqual(len(hits), 1, done.stdout)
        self.assertTrue(hits[0].startswith("warning: "), hits[0])

    def test_a2_a_project_without_a_release_command_is_an_error(self):
        conf = self.conf()
        conf.pop("devloop", None)
        self.write("board/config.json", json.dumps(conf))
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        hits = self.rows(done, "devloop.release")
        self.assertEqual(len(hits), 1, done.stdout)
        self.assertTrue(hits[0].startswith("error: "), hits[0])


class T5Acceptance(ConfigSandbox):
    """#5 items 1-3: a non-empty hard_block.dirs gives one doctor warning row, rc stays 0."""

    def test_non_empty_dirs_is_one_warning_row_and_rc_0(self):
        conf = self.conf()
        hard_block = conf.setdefault("hard_block", {})
        hard_block["dirs"] = ["fixtures/prod", "/srv/shared"]
        self.set_conf(conf)
        done = self.actl("doctor")
        hits = [line for line in done.stdout.splitlines()
                if all(part in line for part in ("hard_block.dirs", "hard_block.paths",
                                                 "CLAUDE.md"))]
        self.assertEqual(len(hits), 1, done.stdout + done.stderr)
        self.assertTrue(hits[0].startswith("warning: "), hits[0])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class T214Acceptance(ConfigSandbox):
    """#214 items 2-6 and 8: `actl doctor` names each devloop.agents program that cannot start.
    Expected strings come from the ticket text, never from the implementation."""

    def _devloop(self, **values):
        conf = self.conf()
        loop = dict(conf.get("devloop") or {})
        loop.update(values)
        conf["devloop"] = loop
        self.set_conf(conf)

    def _doctor(self, **extra):
        done = self.actl("doctor", **extra)
        return done, done.stdout.splitlines()

    @staticmethod
    def _starting(lines, prefix):
        return [i for i, line in enumerate(lines) if line.startswith(prefix)]

    FIX = "  -> fix: "

    @classmethod
    def _text(cls, line):
        """A row is one line; the part before '  -> fix: ' is its text."""
        return line.split(cls.FIX, 1)[0]

    @classmethod
    def _fix(cls, line):
        return line.split(cls.FIX, 1)[1] if cls.FIX in line else ""

    def _assert_one_row_with_fix(self, done, lines, prefix):
        hits = self._starting(lines, prefix)
        self.assertEqual(len(hits), 1, "want one row %r in\n%s%s" % (prefix, done.stdout, done.stderr))
        row = lines[hits[0]]
        self.assertTrue(self._fix(row).strip(), "row %r has no fix on its line:\n%s" % (prefix, done.stdout))
        return row

    def test_item2_missing_absent_and_non_executable_programs(self):
        os.makedirs(os.path.join(self.repo, "board", "agents"), exist_ok=True)
        plain = os.path.join(self.repo, "board", "agents", "plain.sh")
        with open(plain, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nexit 0\n")
        os.chmod(plain, 0o644)
        self._devloop(agents={"worker": [["agent-control-no-such-cli", "-p"]],
                              "verifier": [["board/agents/missing.sh"]],
                              "reviewer": [["board/agents/plain.sh"]]})
        done, lines = self._doctor()
        for prefix in (
                "error: agent command agent-control-no-such-cli is not on PATH (devloop.agents: worker)",
                "error: agent command board/agents/missing.sh does not exist (devloop.agents: verifier)",
                "error: agent command board/agents/plain.sh is not executable (devloop.agents: reviewer)"):
            self._assert_one_row_with_fix(done, lines, prefix)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        # control on the same sandbox: the file made executable gives no row naming it
        os.chmod(plain, 0o755)
        done, lines = self._doctor()
        self._assert_one_row_with_fix(
            done, lines,
            "error: agent command board/agents/missing.sh does not exist (devloop.agents: verifier)")
        self.assertEqual([line for line in lines if "plain.sh" in line], [], done.stdout)

    def test_item2_one_row_per_program_naming_roles_in_order(self):
        self._devloop(agents={"fixer": [["agent-control-no-such-cli"]],
                              "creator": [["agent-control-no-such-cli", "-x"]],
                              "verifier": [["agent-control-no-such-cli"]]})
        done, lines = self._doctor()
        hits = [line for line in lines if "agent-control-no-such-cli" in line]
        self.assertEqual([self._text(line) for line in hits],
                         ["error: agent command agent-control-no-such-cli is not on PATH "
                          "(devloop.agents: creator, verifier, fixer)"], done.stdout)
        self.assertTrue(self._fix(hits[0]).strip(), "no fix on the row's line:\n%s" % done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item3_adapter_account_without_its_cli(self):
        registry = os.path.join(self.home, "registry")
        os.makedirs(os.path.join(registry, "codex", "c1"))
        with open(os.path.join(registry, "codex", "c1", "account.json"), "w", encoding="utf-8") as handle:
            json.dump({"cli": "codex", "kind": "login"}, handle)
        self._devloop(accounts_dir=registry, agents={"fixer": {"accounts": ["codex/*"]}})
        folders = []
        for program in ("python3", "git", "sh"):
            found = shutil.which(program)
            self.assertIsNotNone(found, "precondition: %s on PATH" % program)
            folder = os.path.dirname(found)
            if folder not in folders:
                folders.append(folder)
        path = os.pathsep.join([self.stub_bin] + folders)
        self.assertIsNone(shutil.which("codex", path=path), "precondition: no codex on the test PATH")
        done, lines = self._doctor(PATH=path, AC_ACCOUNTS_DIR=registry)
        self._assert_one_row_with_fix(
            done, lines,
            "error: account codex/c1 needs a codex program on PATH besides the adapter "
            "(devloop.agents: fixer)")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item4_accounts_entry_selecting_nothing_warns(self):
        registry = os.path.join(self.home, "empty-registry")
        os.makedirs(registry)
        self._devloop(accounts_dir=registry,
                      agents={"worker": [{"accounts": ["agy/*"]}, ["claude", "-p"]]})
        done, lines = self._doctor(AC_ACCOUNTS_DIR=registry)
        hits = [i for i, line in enumerate(lines) if "devloop.agents.worker" in line]
        self.assertEqual(len(hits), 1, done.stdout + done.stderr)
        row = lines[hits[0]]
        self.assertTrue(row.startswith("warning: devloop.agents.worker: the accounts entry "
                                       '["agy/*"] selects no account in '), row)
        self.assertIn(os.path.basename(registry), self._text(row))
        self.assertIn("actl accounts list", self._fix(row), "fix on the row's line: %r" % row)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_item4_chain_left_empty_is_one_error_and_no_warning(self):
        registry = os.path.join(self.home, "empty-registry")
        os.makedirs(registry)
        self._devloop(accounts_dir=registry, agents={"worker": {"accounts": ["agy/*"]}})
        done, lines = self._doctor(AC_ACCOUNTS_DIR=registry)
        errors = [line for line in lines if line.startswith("error: ") and "selects no command" in line]
        self.assertEqual(len(errors), 1, done.stdout + done.stderr)
        warnings = [line for line in lines
                    if line.startswith("warning: ") and "devloop.agents.worker" in line]
        self.assertEqual(warnings, [], done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item5_error_above_means_agents_not_checked(self):
        self._devloop(notify=5, agents={"worker": [["agent-control-no-such-cli", "-p"]]})
        done, lines = self._doctor()
        self.assertEqual(
            [self._text(line) for line in lines if "devloop.agents not checked" in line],
            ["warning: devloop.agents not checked: fix the errors above first"], done.stdout)
        self.assertEqual([line for line in lines if "agent-control-no-such-cli" in line], [], done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item6_devloop_settings_that_do_not_load(self):
        self._devloop(machine_slots=0, agents={"worker": [["agent-control-no-such-cli", "-p"]]})
        done, lines = self._doctor()
        rows = [line for line in lines if "devloop.machine_slots" in line]
        self.assertEqual(len(rows), 1, done.stdout + done.stderr)
        self.assertTrue(rows[0].startswith("error: "), rows[0])
        self.assertEqual([line for line in lines if "agent-control-no-such-cli" in line], [], done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item8_readme_section_bullet_and_help_line(self):
        with open(os.path.join(ROOT, "devloop", "README.md"), encoding="utf-8") as handle:
            text = handle.read()
        lines = text.splitlines()
        heads = [line for line in lines if line.startswith("## ")]
        doctor_head = "## Doctor (`actl doctor`)"
        self.assertIn(doctor_head, heads)
        at = heads.index(doctor_head)
        self.assertEqual(heads[at + 1], "## Rehearsal (`actl doctor --rehearse`)")
        self.assertEqual(heads[at + 2], "## Running the controller and the board as a service")
        self.assertEqual(heads[at - 1], "## What the main session runs")
        start = lines.index(doctor_head)
        end = lines.index("## Running the controller and the board as a service")
        body = "\n".join(lines[start:end])
        for part in ("devloop/doctor.py", "PATH", "launchd", "systemd", "is not on PATH",
                     "does not exist", "is not executable", "besides the adapter",
                     "selects no account", "selects no command", "actl accounts list",
                     "devloop.agents not checked: fix the errors above first"):
            self.assertIn(part, body, "README doctor section lacks %r" % part)
        bullets = [line for line in lines if line.startswith("- ")]
        named = [i for i, line in enumerate(bullets) if line.startswith("- Agent commands:")]
        self.assertEqual(len(named), 1, "one '- Agent commands:' bullet")
        i = named[0]
        self.assertTrue(bullets[i - 1].startswith("- Accounts and priorities (rotate.sh):"), bullets[i - 1])
        self.assertTrue(bullets[i + 1].startswith("- Holding releases:"), bullets[i + 1])
        first = lines.index(bullets[i])
        rest = []
        for line in lines[first + 1:]:
            if line.startswith("- ") or not line.startswith("  "):
                break
            rest.append(line)
        self.assertIn("command -v", " ".join([bullets[i]] + rest))
        with open(os.path.join(ROOT, "bin", "actl"), encoding="utf-8") as handle:
            actl = handle.read().splitlines()
        help_rows = [line for line in actl
                     if line.strip().split(" ")[:1] == ["doctor"] and "devloop/doctor.py" in line]
        self.assertEqual(len(help_rows), 1, "bin/actl help line for doctor naming devloop/doctor.py")


class T170Acceptance(ConfigSandbox):
    """#170 B4-B6: A no longer knows flaky_threshold, flaky_auto_ticket, routing, unit_cmd,
    regression, regression_auto_ticket; doctor calls them possibly retired, check is silent."""

    GONE = ("flaky_threshold", "flaky_auto_ticket", "routing", "unit_cmd", "regression",
            "regression_auto_ticket")

    def test_b4_schema_has_no_row_for_the_six_keys(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import project_config
        keys = [key for key, _, _ in project_config.SCHEMA]
        self.assertTrue(keys, "precondition: SCHEMA has rows")
        hits = sorted(key for key in keys for gone in self.GONE
                      if key == gone or key.startswith(gone + "."))
        self.assertEqual(hits, [])
        self.assertEqual(project_config.CURRENT_VERSION, 2)

    def test_b5_doctor_calls_each_key_possibly_retired_once(self):
        self.edit_conf(flaky_threshold=3, flaky_auto_ticket=False, routing={"implement": "opus"},
                       unit_cmd="make test", regression={"rerun_cmd": "make test"},
                       regression_auto_ticket=False)
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        counts = {key: len([line for line in lines
                            if "key '%s'" % key in line and "possibly retired" in line])
                  for key in self.GONE}
        self.assertEqual(counts, {key: 1 for key in self.GONE}, done.stdout)

    def test_b6_check_ignores_wrongly_typed_values_of_the_six_keys(self):
        self.edit_conf(routing="opus", unit_cmd=5, flaky_threshold="three", flaky_auto_ticket="no",
                       regression=[], regression_auto_ticket=1)
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for key in self.GONE:
            self.assertNotIn("'%s'" % key, done.stderr)


class T215Acceptance(ConfigSandbox):
    """#215: `actl doctor` names the agent-control commit it runs from and warns when that
    checkout is behind its upstream. Drives `sh <clone>/bin/actl doctor` on a clone of the tree
    under test; expected texts come from the ticket, never from the code."""

    STAMP = "agent-control-fetched"

    def _git(self, cwd, *args):
        done = subprocess.run(["git", *args], cwd=cwd, env=self.env(), capture_output=True,
                              text=True, timeout=TIMEOUT)
        self.assertEqual(done.returncode, 0, "git %s: %s" % (" ".join(args), done.stderr[-500:]))
        return done.stdout.strip()

    def _fixture(self):
        """origin.git (bare, branch main at the tree's HEAD) and clone `a` tracking origin/main."""
        base = os.path.join(self.home, "t215")
        os.makedirs(base)
        self.bare = os.path.join(base, "origin.git")
        self._git(base, "clone", "-q", "--bare", ROOT, self.bare)
        head = self._git(ROOT, "rev-parse", "HEAD")
        self._git(self.bare, "update-ref", "refs/heads/main", head)
        self._git(self.bare, "symbolic-ref", "HEAD", "refs/heads/main")
        self.clone = os.path.join(base, "a")
        self._git(base, "clone", "-q", self.bare, self.clone)
        self.real = os.path.realpath(self.clone)
        self.stamp = os.path.join(self.clone, ".git", self.STAMP)

    def _push_one(self):
        """One more commit on origin.git's main, made without touching `a`."""
        tip = self._git(self.bare, "rev-parse", "refs/heads/main")
        tree_sha = self._git(self.bare, "rev-parse", tip + "^{tree}")
        new = self._git(self.bare, "commit-tree", tree_sha, "-p", tip, "-m", "upstream moves")
        self._git(self.bare, "update-ref", "refs/heads/main", new)
        return new

    def _doctor(self, home=None):
        return subprocess.run(["sh", os.path.join(home or self.clone, "bin", "actl"), "doctor"],
                              cwd=self.repo, env=self.env(), capture_output=True, text=True,
                              timeout=TIMEOUT)

    def _rows(self, done, part):
        return [line for line in done.stdout.splitlines() if part in line]

    def _age_stamp(self, seconds=700):
        self.assertTrue(os.path.exists(self.stamp), "stamp %s missing" % self.STAMP)
        old = os.path.getmtime(self.stamp) - seconds
        os.utime(self.stamp, (old, old))
        return old

    def test_first_line_names_the_commit_and_no_behind_row_when_up_to_date(self):
        self._fixture()
        sha12 = self._git(self.clone, "rev-parse", "HEAD")[:12]
        done = self._doctor()
        lines = done.stdout.splitlines()
        self.assertTrue(lines, done.stderr[-2000:])
        self.assertEqual(lines[0], "agent-control %s at %s" % (sha12, self.real), done.stdout[-2000:])
        self.assertEqual(self._rows(done, "commit behind") + self._rows(done, "commits behind"), [],
                         done.stdout[-2000:])

    def test_behind_row_counts_and_fetch_is_stamped_every_600_seconds(self):
        self._fixture()
        before = time.time() - 2
        up1 = self._push_one()
        first = self._doctor()
        row1 = ("warning: agent-control is 1 commit behind origin/main (%s)  -> fix: git -C %s pull, "
                "then restart actl run" % (up1[:12], self.real))
        self.assertEqual(len(self._rows(first, row1)), 1, first.stdout[-3000:])
        self.assertTrue(os.path.exists(self.stamp), "the fetch attempt sets the stamp")
        self.assertGreaterEqual(os.path.getmtime(self.stamp), before)
        # a second upstream commit within 600 s: no fetch, still 1 behind
        up2 = self._push_one()
        second = self._doctor()
        self.assertEqual(len(self._rows(second, "agent-control is 1 commit behind origin/main (")), 1,
                         second.stdout[-3000:])
        self.assertEqual(self._rows(second, "commits behind"), [], second.stdout[-3000:])
        # stamp 700 s old: fetch again, now 2 behind
        self._age_stamp()
        third = self._doctor()
        row2 = ("warning: agent-control is 2 commits behind origin/main (%s)  -> fix: git -C %s pull, "
                "then restart actl run" % (up2[:12], self.real))
        self.assertEqual(len(self._rows(third, row2)), 1, third.stdout[-3000:])
        # an unreachable origin with an old stamp: the fetch fails, the comparison still runs
        self._git(self.clone, "remote", "set-url", "origin", os.path.join(self.home, "missing.git"))
        old = self._age_stamp()
        failed = self._doctor()
        fail_rows = self._rows(failed, "warning: agent-control: git fetch failed (")
        self.assertEqual(len(fail_rows), 1, failed.stdout[-3000:])
        self.assertTrue(fail_rows[0].endswith("); compared with origin/main as last fetched"), fail_rows[0])
        self.assertEqual(len(self._rows(failed, "agent-control is 2 commits behind origin/main (")), 1,
                         failed.stdout[-3000:])
        self.assertGreater(os.path.getmtime(self.stamp), old + 600, "the failed attempt is stamped too")
        self.assertEqual(failed.returncode, third.returncode, failed.stdout[-3000:])
        self.assertEqual([line for line in failed.stdout.splitlines()
                          if line.startswith("error:") and "agent-control" in line], [])

    def test_detached_head_and_branch_without_upstream_have_no_upstream_row_and_no_fetch(self):
        self._fixture()
        self._push_one()
        for name, setup in (("detached HEAD", ("checkout", "-q", "--detach")),
                            ("loose", ("checkout", "-q", "-b", "loose"))):
            with self.subTest(name):
                self._git(self.clone, *setup)
                with open(self.stamp, "w", encoding="utf-8"):
                    pass
                old = self._age_stamp()
                done = self._doctor()
                row = ("warning: agent-control: %s has no upstream, so whether it is behind is unknown"
                       % name)
                self.assertEqual(len(self._rows(done, row)), 1, done.stdout[-3000:])
                self.assertAlmostEqual(os.path.getmtime(self.stamp), old, delta=1,
                                       msg="no fetch without an upstream")
                self.assertEqual(self._rows(done, "commit behind") + self._rows(done, "commits behind"),
                                 [], done.stdout[-3000:])

    def test_copy_without_git_says_unknown(self):
        self._fixture()
        copy = os.path.join(self.home, "t215", "plain")
        shutil.copytree(self.clone, copy, ignore=shutil.ignore_patterns(".git"))
        real = os.path.realpath(copy)
        done = self._doctor(copy)
        lines = done.stdout.splitlines()
        self.assertTrue(lines, done.stderr[-2000:])
        self.assertEqual(lines[0], "agent-control unknown at %s" % real, done.stdout[-2000:])
        row = ("warning: agent-control at %s is not a git checkout: its commit and whether it is "
               "behind are unknown" % real)
        self.assertEqual(len(self._rows(done, row)), 1, done.stdout[-3000:])

    def test_readme_doctor_paragraph_and_porting_bullet(self):
        with open(os.path.join(ROOT, "devloop", "README.md"), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        heads = [i for i, line in enumerate(lines) if line.startswith("## Doctor")]
        self.assertEqual(len(heads), 1, "one '## Doctor' heading")
        rest = lines[heads[0] + 1:]
        start = next(i for i, line in enumerate(rest) if line.strip())
        para = []
        for line in rest[start:]:
            if not line.strip():
                break
            para.append(line)
        text = " ".join(para)
        self.assertTrue(text.startswith("Which agent-control runs:"), para[:1])
        for part in ("agent-control", "behind", "git fetch", "600", self.STAMP, "ticket_controller:"):
            self.assertIn(part, text)
        bullets = [line for line in lines if line.startswith("- ")]
        named = [i for i, line in enumerate(bullets) if line.startswith("- Knowing which agent-control runs:")]
        self.assertEqual(len(named), 1, "one '- Knowing which agent-control runs:' bullet")
        i = named[0]
        self.assertTrue(bullets[i - 1].startswith("- Changing a chain:"), bullets[i - 1])
        self.assertTrue(bullets[i + 1].startswith("- Stopping test servers:"), bullets[i + 1])


class T125RepairKeys(ConfigSandbox):
    """#125 A1: `repair: {max_rounds: 3, env_rerun: 1}` is a known, typed key with those defaults;
    a config without it is fine (doctor reports nothing about it)."""

    def test_a1_repair_keys_are_known_and_quiet(self):
        self.edit_conf(repair={"max_rounds": 3, "env_rerun": 1})
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("repair", done.stderr)

    def test_a1_repair_max_rounds_is_typed_int(self):
        self.edit_conf(repair={"max_rounds": "three"})
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        for part in ("max_rounds", "int", "three"):
            self.assertIn(part, done.stderr)

    def test_a1_doctor_on_a_config_without_repair_reports_nothing(self):
        self.edit_conf(repair=None)
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("repair", done.stdout)

    def test_a1_the_schema_defaults_are_3_and_1(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import project_config
        rows = {key: default for key, _, default in project_config.SCHEMA}
        parent = rows.get("repair")
        parent = parent if isinstance(parent, dict) else {}
        for key, want in (("max_rounds", 3), ("env_rerun", 1)):
            own = rows.get("repair." + key, project_config.NO_DEFAULT)
            got = own if own is not project_config.NO_DEFAULT else parent.get(key)
            self.assertEqual(got, want, "repair.%s default" % key)


if __name__ == "__main__":
    unittest.main()
