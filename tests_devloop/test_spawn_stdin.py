"""osx.spawn feeds stdin_text without blocking the parent (issue #34)."""

import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from devloop.core import osx  # noqa: E402

# Sleep before reading, then report how many bytes arrived on stdin.
SLOW_READER = ("import sys, time; time.sleep(2); data = sys.stdin.buffer.read(); "
               "print('got', len(data))")


def open_fds():
    for path in ("/proc/self/fd", "/dev/fd"):
        if os.path.isdir(path):
            return len(os.listdir(path))
    raise unittest.SkipTest("cannot list open fds")


class SpawnStdinTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = os.path.join(self.tmp.name, "agent-1.log")

    def test_large_stdin_does_not_block_and_arrives_whole(self):
        text = "x" * (300 * 1024)
        before = open_fds()
        start = time.time()
        proc = osx.spawn([sys.executable, "-c", SLOW_READER], log_path=self.log, stdin_text=text)
        self.assertLess(time.time() - start, 1.0)
        self.assertIsNone(proc.stdin)
        self.assertEqual(open_fds(), before)          # parent kept no fd for log or stdin
        rc, timed_out = osx.wait(proc, 30)
        self.assertEqual((rc, timed_out), (0, False))
        with open(self.log) as fh:
            self.assertEqual(fh.read().strip(), "got %d" % len(text.encode()))
        self.assertEqual(os.listdir(self.tmp.name), ["agent-1.log"])   # no stdin file left

    def test_timeout_still_applies_while_child_ignores_stdin(self):
        proc = osx.spawn([sys.executable, "-c", "import time; time.sleep(30)"],
                         log_path=self.log, stdin_text="y" * (300 * 1024))
        start = time.time()
        rc, timed_out = osx.wait(proc, 0.5)
        self.assertTrue(timed_out)
        self.assertLess(time.time() - start, 10)

    def test_without_log_uses_temp_dir_and_leaves_nothing(self):
        before = set(os.listdir(tempfile.gettempdir()))
        proc = osx.spawn([sys.executable, "-c", "import sys; sys.exit(len(sys.stdin.read()) != 5)"],
                         stdin_text="hello")
        self.assertEqual(osx.wait(proc, 30), (0, False))
        left = [n for n in set(os.listdir(tempfile.gettempdir())) - before if n.startswith(".stdin-")]
        self.assertEqual(left, [])

    def test_empty_and_absent_stdin(self):
        proc = osx.spawn([sys.executable, "-c", "import sys; sys.exit(len(sys.stdin.read()))"],
                         log_path=self.log, stdin_text="")
        self.assertEqual(osx.wait(proc, 30), (0, False))
        proc = osx.spawn([sys.executable, "-c", "import sys; sys.exit(len(sys.stdin.read()))"],
                         log_path=self.log)
        self.assertEqual(osx.wait(proc, 30), (0, False))

    def test_start_failure_closes_stdin_file(self):
        before = open_fds()
        with self.assertRaises(osx.OSFailure):
            osx.spawn([os.path.join(self.tmp.name, "missing")], log_path=self.log, stdin_text="z" * 1000)
        self.assertEqual(open_fds(), before)
        self.assertEqual(os.listdir(self.tmp.name), ["agent-1.log"])


if __name__ == "__main__":
    unittest.main()
