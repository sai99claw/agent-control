"""core/machine.folder() and the machine-wide slot folder (units)"""

import fcntl
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402
from core import accounts, machine  # noqa: E402


class MachineFolderUnits(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)

    def test_env_set_is_made_absolute(self):
        os.environ[machine.ENV] = "rel/machine"
        self.assertEqual(machine.folder(), os.path.abspath("rel/machine"))

    def test_env_empty_or_unset_is_the_user_database_home_not_HOME(self):
        with tempfile.TemporaryDirectory() as fake_home:
            os.environ["HOME"] = fake_home
            want = os.path.join(accounts.real_home(), ".agent-control", "machine")
            os.environ[machine.ENV] = ""
            self.assertEqual(machine.folder(), want)
            os.environ.pop(machine.ENV)
            self.assertEqual(machine.folder(), want)
            self.assertEqual(os.listdir(fake_home), [])

    def test_computing_it_creates_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[machine.ENV] = os.path.join(tmp, "machine")
            machine.folder()
            self.assertEqual(os.listdir(tmp), [])


class MachineSlotFolderUnits(LoopCase):
    def cfg(self):
        from core.config import Config
        return Config(self.proj)

    def test_harness_points_at_the_temp_machine_folder(self):
        self.assertEqual(os.environ[machine.ENV], os.path.join(self.tmp, "machine"))
        self.assertEqual(self.env[machine.ENV], os.path.join(self.tmp, "machine"))

    def test_env_carries_the_machine_folder(self):
        self.assertEqual(self.cfg().env()[machine.ENV], os.path.join(self.tmp, "machine"))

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
