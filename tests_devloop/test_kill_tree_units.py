"""Units of osx.group_members and the group-wide wait in osx.kill_tree (#228)."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HERE  # noqa: E402,F401  (puts devloop on sys.path)
from core import osx  # noqa: E402

MEMBER = ("import os, signal, sys, time\nd = sys.argv[1]\ndef term(*_):\n    time.sleep(2.0)\n"
          "    open(os.path.join(d, 'ended'), 'w').write('ended')\n    sys.exit(0)\n"
          "signal.signal(signal.SIGTERM, term)\nopen(os.path.join(d, 'ready'), 'w').write('ready')\n"
          "time.sleep(60)\n")
LEADER = ("import subprocess, sys, time\nsys.stdin.read()\n"
          "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\ntime.sleep(60)\n")
ZOMBIE_LEADER = ("import subprocess, sys, time\nc = subprocess.Popen(['true'])\n"
                 "open(sys.argv[1], 'w').write(str(c.pid))\ntime.sleep(60)\n")


def wait_for(path, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if os.path.exists(path):
            return True
        time.sleep(0.02)
    return False


class GroupMembersUnits(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def start(self, argv):
        proc = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(osx.kill_tree, proc.pid, 1.0)
        return proc

    def test_a_zombie_member_is_not_listed(self):
        pidfile = os.path.join(self.d, "child.pid")
        proc = self.start([sys.executable, "-c", ZOMBIE_LEADER, pidfile])
        self.assertTrue(wait_for(pidfile), "the leader never wrote its child's pid")
        time.sleep(0.5)
        self.assertEqual(osx.group_members(proc.pid), [proc.pid])

    def test_ps_parser_leaves_out_zombies_and_other_groups(self):
        text = "  101   100 S\n  102   100 Z+\n  103   200 R\n"
        self.assertEqual(osx._ps_members(text, 100), [101])

    def test_unlistable_group_waits_for_the_leader_only(self):
        proc = self.start([sys.executable, "-c", LEADER, MEMBER, self.d])
        self.assertTrue(wait_for(os.path.join(self.d, "ready")), "the member never got ready")
        real_isdir = os.path.isdir

        def isdir(path):
            return False if path == "/proc" else real_isdir(path)

        with mock.patch.object(osx.os.path, "isdir", side_effect=isdir), \
                mock.patch.object(osx.subprocess, "run", side_effect=OSError("no ps")):
            self.assertIsNone(osx.group_members(proc.pid))
            osx.kill_tree(proc.pid)
        self.assertFalse(os.path.exists(os.path.join(self.d, "ended")))


if __name__ == "__main__":
    unittest.main()
