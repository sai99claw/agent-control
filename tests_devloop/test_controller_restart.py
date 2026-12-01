"""#227: a controller records agent-control's commit and, when that checkout's HEAD moves, starts
nothing new, waits for its own jobs and replaces itself with the new code. Run against a copy of
agent-control (devloop/, scripts/, bin/ in a fresh git repo), so the tree under test is never
committed to. Expected texts from the ticket, not the code."""

import json
import os
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import HOME, LoopCase, git  # noqa: E402

MOVED = "ticket_controller: agent-control moved from %s to %s"


class T227Acceptance(LoopCase):

    def setUp(self):
        super().setUp()
        self.ac = os.path.join(self.tmp, "ac")
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for sub in ("devloop", "scripts", "bin"):
            shutil.copytree(os.path.join(HOME, sub), os.path.join(self.ac, sub), ignore=ignore)
        git(self.ac, "init", "-q", "-b", "main")
        git(self.ac, "add", "-A")
        git(self.ac, "commit", "-q", "-m", "copy")
        self.lock = os.path.join(self.tmp, "wt", "controller.lock")
        self.err_path = os.path.join(self.tmp, "controller.err")
        self.proc = None

    def start(self):
        self.err = open(self.err_path, "w")
        self.addCleanup(self.err.close)
        self.proc = subprocess.Popen(
            ["python3", os.path.join(self.ac, "devloop", "ticket_controller.py"), "--forever"],
            cwd=self.proj, env=self.env, stdout=subprocess.DEVNULL, stderr=self.err)
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                pass

    def stamp(self):
        try:
            with open(self.lock) as fh:
                text = fh.read()
        except OSError:
            return {}
        if not text.strip():
            return {}                      # emptied for a moment at the restart
        try:
            return json.loads(text)
        except ValueError:
            return {}

    def stderr_lines(self):
        with open(self.err_path) as fh:
            return fh.read().splitlines()

    def wait_for(self, cond, seconds, what):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if cond():
                return
            time.sleep(0.1)
        self.fail("%s not within %d s; stderr:\n%s" % (what, seconds, "\n".join(self.stderr_lines())))

    def head(self):
        return git(self.ac, "rev-parse", "HEAD")

    def moved_lines(self, old, new):
        return [ln for ln in self.stderr_lines() if ln.startswith(MOVED % (old[:12], new[:12]))]

    def test_stamp_has_ac_sha(self):
        """Item 1: right after start the lock's stamp holds ac_sha beside pid, host, boot, started."""
        self.start()
        self.wait_for(lambda: self.stamp().get("pid") == self.proc.pid, 20, "the stamp")
        st = self.stamp()
        self.assertEqual(st.get("ac_sha"), self.head())
        self.assertTrue({"pid", "host", "boot", "started"} <= set(st), st)
        self.proc.terminate()
        self.assertEqual(self.proc.wait(timeout=60), 0)

    def test_records_sha_and_restarts_when_idle(self):
        """Items 2, 4 (acceptance 7): the stamp's ac_sha, then the idle restart in the same pid."""
        old = self.head()
        self.start()
        self.wait_for(lambda: self.stamp().get("ac_sha") == old and self.stamp().get("pid") == self.proc.pid,
                      20, "stamp with ac_sha %s" % old)
        git(self.ac, "commit", "-q", "--allow-empty", "-m", "moved")
        new = self.head()
        self.wait_for(lambda: self.stamp().get("ac_sha") == new and self.stamp().get("pid") == self.proc.pid,
                      20, "stamp with ac_sha %s" % new)
        self.assertIsNone(self.proc.poll())
        self.assertEqual(len(self.moved_lines(old, new)), 1, self.stderr_lines())
        self.proc.terminate()
        self.assertEqual(self.proc.wait(timeout=60), 0)

    def test_holds_dispatch_until_own_jobs_end(self):
        """Item 3 (acceptance 8): no dispatch while the restart waits; both land after the gate."""
        gate = os.path.join(self.tmp, "gate")
        self.env["FAKE_GATE"] = gate
        self.plan(worker={"1": ["gated"]})
        self.add(1)
        old = self.head()
        self.start()
        self.wait_for(lambda: self.state(1) == "running" and self.stamp().get("ac_sha") == old,
                      60, "ticket 1 running")
        git(self.ac, "commit", "-q", "--allow-empty", "-m", "moved")
        new = self.head()
        self.wait_for(lambda: self.moved_lines(old, new), 20, "the moved line")
        self.add(2)
        until = time.time() + 2.0
        while time.time() < until:
            self.assertEqual(self.state(1), "running")
            self.assertEqual(self.state(2), "ready")
            time.sleep(0.1)
        open(gate, "w").close()
        self.wait_for(lambda: self.state(1) == "landed" and self.state(2) == "landed", 120, "both landed")
        st = self.stamp()
        self.assertEqual((st.get("ac_sha"), st.get("pid")), (new, self.proc.pid))
        self.assertEqual(len(self.moved_lines(old, new)), 1, self.stderr_lines())



class RestartWithLostChildren(LoopCase):
    """Review 18: a child whose group job was cleared elsewhere does not hold a restart forever."""

    def test_run_restarts_once_only_unreferenced_exited_children_are_left(self):
        from unittest import mock
        import ticket_controller
        from core.config import Config
        self.pool.update(lambda tx: tx.put_group({"id": "g1", "branch": "int/g1", "state": "stuck",
                                                  "members": [], "fix_round": 0, "job": None}), "test: g1")
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.restart_to = "0" * 40
        c.children["regression:g1"] = mock.Mock(pid=4252, returncode=0, poll=mock.Mock(return_value=0))
        with mock.patch.object(c, "check_home"), \
                mock.patch.object(c, "remind", side_effect=[None, AssertionError("a second loop: no restart")]):
            self.assertEqual(c.run(forever=True), ticket_controller.RESTART)
        self.assertEqual(c.children, {})

if __name__ == "__main__":
    unittest.main()
