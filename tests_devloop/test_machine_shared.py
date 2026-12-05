"""#224: machine slots, the exclusive mark and the test-run counter live in one machine folder shared
by every project on the machine."""

import fcntl
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, LoopCase, git  # noqa: E402
from core.pool import Pool  # noqa: E402
from core import machine  # noqa: E402


class T224Acceptance(LoopCase):
    """Two projects (P1 = the harness project, P2 made here) sharing KEEPDAG_MACHINE_DIR = <tmp>/machine."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        self.machine = os.path.join(self.tmp, "machine")
        self.env["KEEPDAG_MACHINE_DIR"] = os.environ["KEEPDAG_MACHINE_DIR"] = self.machine
        self.slots_dir = os.path.join(self.machine, "slots")
        self.p1 = self.proj
        self.p2 = os.path.join(self.tmp, "proj2")
        os.makedirs(os.path.join(self.p2, "board"))
        with open(os.path.join(self.p1, "board", "config.json")) as fh:
            cfg = json.load(fh)
        cfg["devloop"]["pool"] = os.path.join(self.tmp, "pool2")
        cfg["devloop"]["worktrees"] = os.path.join(self.tmp, "wt2")
        with open(os.path.join(self.p2, "board", "config.json"), "w") as fh:
            json.dump(cfg, fh)
        with open(os.path.join(self.p2, "README.md"), "w") as fh:
            fh.write("two\n")
        git(self.p2, "init", "-q", "-b", "main")
        git(self.p2, "config", "user.name", "t")
        git(self.p2, "config", "user.email", "t@t")
        git(self.p2, "add", "-A")
        git(self.p2, "commit", "-q", "-m", "init")
        self.pool2 = Pool(os.path.join(self.tmp, "pool2"), remote=None).init()

    # ------------------------------------------------------------ helpers

    def _set(self, proj, **devloop):
        path = os.path.join(proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["devloop"].update(devloop)
        with open(path, "w") as fh:
            json.dump(cfg, fh)

    def _cfg(self, proj):
        from core.config import Config
        return Config(proj)

    def _hold(self, name):
        """Another file description (this test process) holds LOCK_EX on <machine>/slots/<name>;
        returns its fd, to be closed by the caller in a finally."""
        os.makedirs(self.slots_dir, exist_ok=True)
        fd = os.open(os.path.join(self.slots_dir, name), os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    def _free(self, name):
        """True when a non-blocking LOCK_EX on <machine>/slots/<name> from another description succeeds."""
        os.makedirs(self.slots_dir, exist_ok=True)
        fd = os.open(os.path.join(self.slots_dir, name), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
        finally:
            os.close(fd)

    def _p2_env(self, **extra):
        env = dict(self.env, KEEPDAG_ROOT=self.p2)
        env.update(extra)
        return env

    def _run(self, proj, script, *args, timeout=120, env=None):
        return subprocess.run(["python3", os.path.join(LOOP, script)] + list(args), cwd=proj,
                              env=env or dict(self.env, KEEPDAG_ROOT=proj), capture_output=True, text=True,
                              timeout=timeout)

    def _machine_module(self):
        self.assertIsNotNone(importlib.util.find_spec("core.machine"), "no devloop/core/machine.py")
        from core import machine
        return machine

    # ------------------------------------------------------------ item 1

    def test_item1_folder_from_the_variable_or_the_user_database_home(self):
        import pwd
        machine = self._machine_module()
        self.assertEqual(machine.ENV, "KEEPDAG_MACHINE_DIR")
        target = os.path.join(self.tmp, "not-made", "machine")
        os.environ["KEEPDAG_MACHINE_DIR"] = target
        self.assertEqual(machine.folder(), target)
        os.environ["KEEPDAG_MACHINE_DIR"] = os.path.join("relative", "m")
        self.assertEqual(machine.folder(), os.path.abspath(os.path.join("relative", "m")))
        os.environ["KEEPDAG_MACHINE_DIR"] = target
        machine.folder()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "not-made")), "folder() made the folder")
        fake_home = os.path.join(self.tmp, "fake-home")
        os.makedirs(fake_home)
        for unset in (True, False):
            with self.subTest(unset=unset):
                if unset:
                    os.environ.pop("KEEPDAG_MACHINE_DIR", None)
                else:
                    os.environ["KEEPDAG_MACHINE_DIR"] = ""
                os.environ["HOME"] = fake_home
                want = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".keepdag", "machine")
                self.assertEqual(machine.folder(), want)
                self.assertEqual(os.listdir(fake_home), [], "folder() made something under $HOME")

    # ------------------------------------------------------------ item 2

    def test_item2_both_projects_count_in_the_same_machine_folder(self):
        from core import slots
        self._set(self.p1, machine_slots=1)
        self._set(self.p2, machine_slots=1)
        one, two = slots.slot_dir(self._cfg(self.p1)), slots.slot_dir(self._cfg(self.p2))
        self.assertEqual(one, self.slots_dir)
        self.assertEqual(two, self.slots_dir)

    # ------------------------------------------------------------ item 3

    def test_item3_config_env_carries_the_machine_folder(self):
        self._set(self.p1, machine_slots=1)
        os.environ["KEEPDAG_MACHINE_DIR"] = os.path.join("relative", "m")
        got = self._cfg(self.p1).env().get("KEEPDAG_MACHINE_DIR")
        self.assertEqual(got, os.path.abspath(os.path.join("relative", "m")))
        os.environ.pop("KEEPDAG_MACHINE_DIR")
        import pwd
        got = self._cfg(self.p1).env().get("KEEPDAG_MACHINE_DIR")
        self.assertEqual(got, os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".keepdag", "machine"))

    # ------------------------------------------------------------ item 4

    def test_item4_p2_waits_for_the_slot_p1_holds(self):
        from core import slots
        self._set(self.p1, machine_slots=1)
        self._set(self.p2, machine_slots=1)
        first = slots.take(self._cfg(self.p1), None)
        self.addCleanup(first.release)
        self.assertTrue(first.held)
        second = slots.take(self._cfg(self.p2), time.time() + 1)
        if second is not None:
            self.addCleanup(second.release)
        self.assertIsNone(second, "P2 got a slot while P1 held the machine's only one")
        first.release()
        second = slots.take(self._cfg(self.p2), time.time() + 1)
        self.assertIsNotNone(second, "P2 got no slot after P1 released it")
        self.addCleanup(second.release)
        self.assertTrue(second.held)
        self.assertEqual(second.path, os.path.join(self.slots_dir, "slot-0"))
        for wt in ("wt", "wt2"):
            self.assertFalse(os.path.exists(os.path.join(self.tmp, wt, "slots")),
                             "%s/slots was written" % wt)

    # ------------------------------------------------------------ item 5

    def test_item5_machine_slots_n_takes_slot_0_to_n_minus_1_of_the_machine(self):
        from core import slots
        self._set(self.p1, machine_slots=1)
        self._set(self.p2, machine_slots=2)
        first = slots.take(self._cfg(self.p1), None)
        self.addCleanup(first.release)
        self.assertEqual(first.path, os.path.join(self.slots_dir, "slot-0"))
        second = slots.take(self._cfg(self.p2), time.time() + 1)
        self.assertIsNotNone(second)
        self.addCleanup(second.release)
        self.assertTrue(second.path.endswith("slot-1"), second.path)
        third = slots.take(self._cfg(self.p2), time.time() + 1)
        if third is not None:
            self.addCleanup(third.release)
        self.assertIsNone(third, "P2 got a third slot while slot-0 and slot-1 were held")

    # ------------------------------------------------------------ item 6

    def test_item6_a_non_exclusive_project_honours_the_mark(self):
        from core import slots
        self._set(self.p2, machine_slots=2, regression_exclusive=False)
        ran = os.path.join(self.tmp, "ran-ids.txt")
        fd = self._hold("exclusive")
        try:
            run = slots.take_test_run(self._cfg(self.p2), time.time() + 1)
            if run is not None:
                self.addCleanup(run.release)
            self.assertIsNone(run, "P2's test run started while the mark was held")
            res = self._run(self.p2, "run_tests.py", "suite.base", env=self._p2_env(FAKE_RUN_IDS=ran))
            self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
            self.assertIn("machine busy", res.stderr)
            self.assertFalse(os.path.exists(ran), "run_tests.py ran tests while the mark was held")
        finally:
            os.close(fd)
        # the mark is free: the same command runs (the fixture works) and take_test_run holds slots/tests
        res = self._run(self.p2, "run_tests.py", "suite.base", env=self._p2_env(FAKE_RUN_IDS=ran))
        self.assertNotIn("machine busy", res.stderr)
        self.assertTrue(os.path.exists(ran), "run_tests.py ran nothing with the mark free: " + res.stderr)
        run = slots.take_test_run(self._cfg(self.p2), time.time() + 1)
        self.assertIsNotNone(run)
        self.addCleanup(run.release)
        self.assertFalse(self._free("tests"), "no LOCK_SH on slots/tests while the test run is held")
        run.release()
        self.assertTrue(self._free("tests"), "slots/tests still locked after release()")

    def test_item6_a_nested_run_takes_no_slot_but_the_share_and_the_mark_check(self):
        from core import slots
        self._set(self.p1, machine_slots=1, regression_exclusive=True)
        self._set(self.p2, machine_slots=1, regression_exclusive=False)
        os.environ[slots.ENV] = os.path.join(self.slots_dir, "slot-0")
        for proj in (self.p1, self.p2):
            with self.subTest(project=os.path.basename(proj)):
                fd = self._hold("exclusive")
                try:
                    run = slots.take_test_run(self._cfg(proj), time.time() + 1)
                    if run is not None:
                        self.addCleanup(run.release)
                    self.assertIsNone(run, "a nested test run started while the mark was held")
                finally:
                    os.close(fd)
                run = slots.take_test_run(self._cfg(proj), time.time() + 1)
                self.assertIsNotNone(run)
                self.addCleanup(run.release)
                self.assertTrue(run.held, "the nested run holds nothing (no slots/tests share)")
                self.assertTrue(self._free("slot-0"), "the nested run took a slot")
                self.assertFalse(self._free("tests"), "no LOCK_SH on slots/tests while the nested run is held")
                run.release()
                self.assertTrue(self._free("tests"), "slots/tests still locked after release()")

    # ------------------------------------------------------------ item 7

    def test_item7_a_non_exclusive_regression_is_kept_off_by_the_mark(self):
        self._set(self.p2, machine_slots=1, regression_exclusive=False, regression_timeout_seconds=2)
        out = os.path.join(self.tmp, "regression.json")
        fd = self._hold("exclusive")
        try:
            self._run(self.p2, "regression.py", "--branch", "main", "--out", out)
        finally:
            os.close(fd)
        with open(out) as fh:
            got = json.load(fh)
        self.assertEqual(got.get("status"), "unmeasured", got.get("summary"))
        self.assertTrue(str(got.get("summary")).startswith("could not measure: "), got.get("summary"))
        # with the mark free the same regression measures (the fixture can run one)
        os.remove(out)
        self._run(self.p2, "regression.py", "--branch", "main", "--out", out)
        with open(out) as fh:
            again = json.load(fh)
        self.assertNotEqual(again.get("status"), "unmeasured", again.get("summary"))

    def test_item7_an_exclusive_regression_takes_the_machine_folder(self):
        self._set(self.p2, machine_slots=1, regression_exclusive=True, regression_timeout_seconds=2)
        out = os.path.join(self.tmp, "regression.json")
        fd = self._hold("exclusive")
        try:
            self._run(self.p2, "regression.py", "--branch", "main", "--out", out)
        finally:
            os.close(fd)
        with open(out) as fh:
            got = json.load(fh)
        self.assertEqual(got.get("status"), "unmeasured", got.get("summary"))
        self.assertTrue(str(got.get("summary")).startswith("could not measure: "), got.get("summary"))

    # ------------------------------------------------------------ item 8

    def _add_to(self, pool, ident):
        saved = self.pool
        self.pool = pool
        try:
            self.add(ident)
        finally:
            self.pool = saved

    def test_item8_two_controllers_never_run_two_agents_at_once(self):
        self._set(self.p1, machine_slots=1)
        self._set(self.p2, machine_slots=1)
        self._add_to(self.pool, 1)
        self._add_to(self.pool2, 2)
        log = os.path.join(self.tmp, "intervals.txt")
        procs = []
        for proj in (self.p1, self.p2):
            env = dict(self.env, KEEPDAG_ROOT=proj, FAKE_INTERVALS=log, FAKE_HOLD="1.5")
            out = open(os.path.join(self.tmp, "controller-%s.log" % os.path.basename(proj)), "w+")
            self.addCleanup(out.close)
            proc = subprocess.Popen(["python3", os.path.join(LOOP, "ticket_controller.py")], cwd=proj,
                                    env=env, stdout=out, stderr=subprocess.STDOUT, text=True)
            self.addCleanup(lambda p=proc: p.poll() is None and p.terminate())
            procs.append((proc, out))
        for proc, out in procs:
            try:
                code = proc.wait(300)
            except subprocess.TimeoutExpired:
                proc.terminate()
                code = None
            out.seek(0)
            self.assertEqual(code, 0, out.read()[-3000:])
        self.assertEqual(self.pool.snapshot().ticket("1").get("state"), "landed")
        self.assertEqual(self.pool2.snapshot().ticket("2").get("state"), "landed")
        with open(log) as fh:
            rows = [line.split() for line in fh if line.strip()]
        agents = [(" ".join(r[:-2]), float(r[-2]), float(r[-1])) for r in rows if r[0] == "agent"]
        self.assertTrue(any(n.endswith(" 1") for n, _, _ in agents) and any(n.endswith(" 2") for n, _, _ in agents),
                        agents)
        overlaps = [(a, b) for i, a in enumerate(agents) for b in agents[i + 1:]
                    if a[1] < b[2] and b[1] < a[2]]
        self.assertEqual(overlaps, [], "agent intervals overlap across the two projects")


class MachineSlotFolderUnits(LoopCase):
    def cfg(self):
        from core.config import Config
        return Config(self.proj)

    def test_harness_points_at_the_temp_machine_folder(self):
        self.assertEqual(os.environ[machine.ENV], os.path.join(self.tmp, "machine"))
        self.assertEqual(self.env[machine.ENV], os.path.join(self.tmp, "machine"))

    def test_slots_in_use_counts_the_machine_folder(self):
        from core import host, slots
        self.config(machine_slots=2)
        cfg = self.cfg()
        self.assertEqual(slots.slot_dir(cfg), os.path.join(self.tmp, "machine", "slots"))
        os.makedirs(slots.slot_dir(cfg))
        fd = os.open(os.path.join(slots.slot_dir(cfg), "slot-1"), os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.assertEqual(host.slots_in_use(cfg), 1)
        finally:
            os.close(fd)
        self.assertEqual(host.slots_in_use(cfg), 0)
        self.assertFalse(os.path.exists(os.path.join(cfg.worktree_root, "slots")))


if __name__ == "__main__":
    unittest.main()
